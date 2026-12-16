package com.nagi4757.ec.api.refund.application

import com.nagi4757.ec.api.payment.application.CreateProviderRefundRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.PaymentFlowVerification
import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import com.nagi4757.ec.api.payment.application.ProviderRefundCreateResult
import com.nagi4757.ec.api.payment.application.ProviderRefundListResult
import com.nagi4757.ec.api.payment.application.ProviderRefundLookupResult
import com.nagi4757.ec.api.payment.application.ProviderRefundSnapshot
import com.nagi4757.ec.api.payment.application.ProviderRefundStatus
import com.nagi4757.ec.api.payment.application.RefundPaymentResult
import com.nagi4757.ec.api.payment.application.RefundPaymentStatus
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.refund.domain.model.RefundAttempt
import com.nagi4757.ec.api.refund.domain.repository.RefundAttemptRepository
import org.slf4j.LoggerFactory
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.stereotype.Service
import java.util.UUID

/**
 * Returns the money for a PAY.JP charge, in full, and finds out what happened
 * (ADR-004 B4). The step between R1 and R3 of [RefundCoordinator] for a charge whose
 * provider is PAY.JP; R2 ([RefundResultService]) stays the only write of an outcome.
 *
 * The provider's refund object decides, never the flow: a refunded flow stays
 * `succeeded`. In order:
 *
 * 1. A refund id is stored: `GET` it.
 * 2. A request was sent before but no id came back: look among the flow's refunds
 *    for exactly one carrying this attempt's metadata. This runs even when sending is
 *    blocked, so a refund whose answer was lost is recovered without sending.
 * 3. Otherwise, after checking the flow itself (id, amount, amount received,
 *    currency, capture method, live mode, its metadata, `succeeded`), claim the send
 *    and request the refund with the key stored on the attempt.
 *
 * Anything that cannot be decided (a failed lookup, several candidates, a refund on
 * the flow that is not ours, a mismatch) changes nothing and sends nothing: the
 * attempt stays unresolved, its order stays in REFUND_PENDING, and an operator
 * resolves it. Time alone never turns an unknown refund into a failure.
 *
 * [lookUp] runs steps 1 and 2 alone, for the automatic reconciliation: it never sends,
 * not even with the stored key.
 *
 * No transaction of its own: provider calls stay outside every transaction.
 */
@Service
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
class PaymentFlowRefundService(
    private val refundAttemptRepository: RefundAttemptRepository,
    private val resultService: RefundResultService,
    private val provider: PaymentFlowProvider,
    private val limiter: ProviderCallLimiter
) {
    private val log = LoggerFactory.getLogger(javaClass)

    /** Moves the attempt as far as the provider's answers allow and returns it as it now stands. */
    fun drive(attempt: RefundAttempt, charge: PaymentAttempt): RefundAttempt =
        findExisting(attempt, charge) ?: send(attempt, charge, requireNotNull(charge.externalPaymentId))

    /**
     * Steps 1 and 2 without step 3: the refund by its stored id, or ours on the flow
     * when a request was sent before. A refund that was never sent, or that nothing
     * was found for, stays as it is; only a customer's or an operator's request sends.
     */
    fun lookUp(attempt: RefundAttempt, charge: PaymentAttempt): RefundAttempt =
        findExisting(attempt, charge) ?: attempt

    /** A customer's retry of a refund counts against the customer's limit. */
    fun admitsCustomer(userId: Long): Boolean = limiter.tryAcquire(ProviderCallLimit.CUSTOMER, userId.toString())

    /** An operator's reconcile counts against the order's limit. */
    fun admitsOperator(orderId: Long): Boolean = limiter.tryAcquire(ProviderCallLimit.OPERATOR_ORDER, orderId.toString())

    /** The attempt as the lookups leave it, or null when nothing was found and a send is next. */
    private fun findExisting(attempt: RefundAttempt, charge: PaymentAttempt): RefundAttempt? {
        val flowId = requireNotNull(charge.externalPaymentId)

        attempt.externalRefundId?.let { refundId ->
            return when (val lookup = provider.getRefund(refundId)) {
                is ProviderRefundLookupResult.Found -> apply(attempt, charge, lookup.refund, refundId, fromCreate = false)
                ProviderRefundLookupResult.Unavailable -> attempt
            }
        }

        if (attempt.providerRequestState == null) return null
        return when (val found = findOnFlow(attempt, flowId)) {
            is OnFlow.Ours -> apply(attempt, charge, found.refund, null, fromCreate = false)
            OnFlow.Undecidable -> attempt
            OnFlow.None -> null
        }
    }

    private fun send(attempt: RefundAttempt, charge: PaymentAttempt, flowId: String): RefundAttempt {
        val attemptId = requireNotNull(attempt.id)
        if (!flowIsRefundable(attemptId, charge, flowId)) return attempt

        val newKey = newRequestKey(attemptId)
        val claim = refundAttemptRepository.claimProviderRequest(attemptId, newKey)
        val current = claim.attempt
        // The key is written once, so it is the new one only if no request was ever
        // sent for this attempt: this send is then the original request.
        val original = current.providerRequestKey == newKey
        if (!claim.granted) {
            // Another request owns the send, the last answer must not be replayed,
            // a refund id is already known, or the provider may no longer keep the
            // key. Nothing is sent and the key is never replaced.
            log.warn(
                "Refund request for attempt {} is not sent (status {}, state {}, first sent {})",
                attemptId,
                current.status,
                current.providerRequestState,
                current.providerRequestSentAt
            )
            return current
        }

        val result = provider.createRefund(
            CreateProviderRefundRequest(
                paymentFlowId = flowId,
                amountJpy = current.amountJpy,
                idempotencyKey = requireNotNull(current.providerRequestKey),
                orderId = current.orderId,
                paymentAttemptId = requireNotNull(charge.id),
                refundAttemptId = attemptId
            )
        )
        return when (result) {
            is ProviderRefundCreateResult.Created -> apply(current, charge, result.refund, null, fromCreate = true)
            is ProviderRefundCreateResult.Unknown -> {
                if (result.sameKeyResendable) {
                    refundAttemptRepository.markProviderRequestResendable(attemptId)
                } else {
                    refundAttemptRepository.blockProviderRequest(attemptId)
                }
                log.warn(
                    "Refund request for attempt {} has no known outcome (same key resendable: {})",
                    attemptId,
                    result.sameKeyResendable
                )
                record(attemptId, RefundPaymentStatus.REFUND_UNKNOWN, null)
            }
            is ProviderRefundCreateResult.Rejected -> rejected(current, charge, flowId, result, original)
        }
    }

    /**
     * The provider refused the request.
     *
     * - `already_refunded` and `refund_exceeds_payment` say the flow was refunded by
     *   something; that is never this attempt's success, so only a refund of ours
     *   found on the flow may decide, and nothing is sent again.
     * - A refusal of the original request is the provider's answer about this refund:
     *   none was made, so the refund failed. Its answer is stored under the key and
     *   would only be replayed, so nothing is sent again.
     * - A refusal of a re-send says nothing about the original request, whose answer
     *   was lost: PAY.JP may refuse a request before it reaches the key (401, 403),
     *   or replay a refusal it stored for it. The original stays unknown.
     *   - After a refusal of the credentials, every send is refused alike until they
     *     change, so nothing is sent for this attempt again. Lookups still run and
     *     recover the original if it was made; otherwise an operator resolves it.
     *   - After any other refusal, the original may still be sent with the same key
     *     while it is kept.
     */
    private fun rejected(
        attempt: RefundAttempt,
        charge: PaymentAttempt,
        flowId: String,
        refusal: ProviderRefundCreateResult.Rejected,
        original: Boolean
    ): RefundAttempt {
        val attemptId = requireNotNull(attempt.id)
        val code = refusal.code
        if (code in FLOW_ALREADY_REFUNDED) {
            refundAttemptRepository.blockProviderRequest(attemptId)
            val found = findOnFlow(attempt, flowId)
            if (found is OnFlow.Ours) return apply(attempt, charge, found.refund, null, fromCreate = false)
            log.error(
                "Refund request for attempt {} was refused ({}): the flow is already refunded; left for an operator",
                attemptId,
                code
            )
            return record(attemptId, RefundPaymentStatus.REFUND_UNKNOWN, null)
        }
        if (!original) {
            if (refusal.credentialsRefused) {
                refundAttemptRepository.blockProviderRequest(attemptId)
                log.error(
                    "Re-sent refund request for attempt {} was refused for the credentials ({}); " +
                        "the original stays unknown and is not sent again",
                    attemptId,
                    code
                )
            } else {
                refundAttemptRepository.markProviderRequestResendable(attemptId)
                log.warn("Re-sent refund request for attempt {} was refused ({}); the original stays unknown", attemptId, code)
            }
            return record(attemptId, RefundPaymentStatus.REFUND_UNKNOWN, null)
        }
        refundAttemptRepository.blockProviderRequest(attemptId)
        log.warn("Refund request for attempt {} was refused by the provider ({})", attemptId, code)
        return resultService.recordProviderFailure(attemptId, null).attempt
    }

    private fun apply(
        attempt: RefundAttempt,
        charge: PaymentAttempt,
        refund: ProviderRefundSnapshot,
        expectedRefundId: String?,
        fromCreate: Boolean
    ): RefundAttempt {
        val attemptId = requireNotNull(attempt.id)
        val problems = ProviderRefundVerification.mismatches(refund, attempt, charge, expectedRefundId, provider.liveMode)
        if (problems.isNotEmpty()) {
            log.error(
                "Refund {} for attempt {} failed the checks {}; nothing recorded, left for an operator",
                refund.id,
                attemptId,
                problems
            )
            if (!fromCreate) return attempt
            // Something was refunded in answer to our request, but not what we asked
            // for. Never sent again, and held as unresolved.
            refundAttemptRepository.blockProviderRequest(attemptId)
            return record(attemptId, RefundPaymentStatus.REFUND_UNKNOWN, null)
        }

        return when (refund.status) {
            ProviderRefundStatus.SUCCEEDED -> record(attemptId, RefundPaymentStatus.REFUNDED, refund.id)
            // Not a success yet. The id is kept so the next look is a GET.
            ProviderRefundStatus.PENDING, ProviderRefundStatus.REQUIRES_ACTION ->
                record(attemptId, RefundPaymentStatus.REFUND_UNKNOWN, refund.id)
            ProviderRefundStatus.FAILED, ProviderRefundStatus.CANCELED ->
                resultService.recordProviderFailure(attemptId, refund.id).attempt
            ProviderRefundStatus.UNKNOWN -> {
                log.error("Refund {} for attempt {} has a status this code does not know", refund.id, attemptId)
                record(attemptId, RefundPaymentStatus.REFUND_UNKNOWN, refund.id)
            }
        }
    }

    /**
     * Exactly one refund of this attempt on the flow, matched on our metadata. Any
     * refund on the flow that is not ours and may have moved money makes the
     * question undecidable: something else refunded this payment.
     */
    private fun findOnFlow(attempt: RefundAttempt, flowId: String): OnFlow {
        val listed = provider.listRefunds(flowId) as? ProviderRefundListResult.Found ?: return OnFlow.Undecidable
        val attemptId = requireNotNull(attempt.id)
        if (listed.hasMore) {
            log.error("Payment flow {} has more refunds than one page; attempt {} left for an operator", flowId, attemptId)
            return OnFlow.Undecidable
        }
        val (ours, others) = listed.refunds.partition { it.metadataRefundAttemptId == attemptId.toString() }
        val foreign = others.filter { it.status != ProviderRefundStatus.FAILED && it.status != ProviderRefundStatus.CANCELED }
        if (foreign.isNotEmpty() || ours.size > 1) {
            log.error(
                "Payment flow {} holds {} refunds of attempt {} and {} other refunds that may have moved money; " +
                    "left for an operator",
                flowId,
                ours.size,
                attemptId,
                foreign.size
            )
            return OnFlow.Undecidable
        }
        return ours.singleOrNull()?.let { OnFlow.Ours(it) } ?: OnFlow.None
    }

    /** The charge's flow, as the provider sees it now, still matches what we refund. */
    private fun flowIsRefundable(attemptId: Long, charge: PaymentAttempt, flowId: String): Boolean {
        val flow = when (val lookup = provider.get(flowId)) {
            is PaymentFlowLookupResult.Found -> lookup.flow
            PaymentFlowLookupResult.Unavailable -> return false
        }
        val problems = PaymentFlowVerification.mismatches(flow, charge, flowId, provider.liveMode)
            .let { if (flow.status != PaymentFlowStatus.SUCCEEDED) it + "status ${flow.status}" else it }
        if (problems.isNotEmpty()) {
            log.error("Payment flow {} for refund attempt {} failed the checks {}; nothing sent", flowId, attemptId, problems)
            return false
        }
        return true
    }

    private fun record(attemptId: Long, status: RefundPaymentStatus, refundId: String?): RefundAttempt =
        resultService.record(attemptId, RefundPaymentResult(status, refundId)).attempt

    /** As for a payment flow: readable for an operator, unique across databases. */
    private fun newRequestKey(attemptId: Long): String = "ec-pr-$attemptId-${UUID.randomUUID()}"

    private sealed interface OnFlow {
        data class Ours(val refund: ProviderRefundSnapshot) : OnFlow
        data object None : OnFlow
        data object Undecidable : OnFlow
    }

    private companion object {
        val FLOW_ALREADY_REFUNDED = setOf("already_refunded", "refund_exceeds_payment")
    }
}
