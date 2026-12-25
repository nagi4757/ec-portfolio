package com.nagi4757.ec.api.checkout.application

import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.NewPaymentsSuspendedException
import com.nagi4757.ec.api.common.error.PaymentIdempotencyConflictException
import com.nagi4757.ec.api.common.error.PaymentMethodProviderMismatchException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.common.error.TooManyRequestsException
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.order.domain.repository.OrderRepository
import com.nagi4757.ec.api.payment.application.ChargePaymentResult
import com.nagi4757.ec.api.payment.application.ChargePaymentStatus
import com.nagi4757.ec.api.payment.application.ClientSecret
import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowPageResult
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.PaymentFlowSnapshot
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.PaymentFlowVerification
import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import com.nagi4757.ec.api.payment.application.ReconcileOutcome
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.payment.domain.repository.ProviderPaymentIdOutcome
import com.nagi4757.ec.api.payment.infra.payjp.PayjpProperties
import org.slf4j.LoggerFactory
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.dao.DuplicateKeyException
import org.springframework.stereotype.Service
import java.util.UUID

/**
 * Checkout with a payment flow that the customer pays in the browser (ADR-004).
 *
 *   start   -> T1 reserve, then one flow per attempt: the create key is recorded
 *              before the request, the flow id is stored under a fence, and the
 *              client secret is returned only after that commit
 *   resume  -> start for the order's owner without the request: a page that lost
 *              the client secret (reload, return from 3-D Secure) gets it again
 *   refresh -> the server looks the flow up and settles it (T2 / T3 / T4)
 *   cancel  -> the flow is cancelled at the provider and decided by a lookup
 *   reconcile -> the automatic pass and the webhook processor, without a customer:
 *              lookups only, never a create, a cancel or a new key
 *
 * No transaction of its own: provider calls stay outside every transaction, as the
 * gateway call does in [CheckoutCoordinator]. Every customer call counts against the
 * customer's limit before anything is read ([ProviderCallLimit.CUSTOMER]).
 *
 * ## The hand-out fence
 *
 * A database lock orders writes; it cannot make an HTTP response atomic with them,
 * and a response may still be on its way after the lock is gone. So the rules are
 * stated in terms of what is stored:
 *
 * - A client secret is returned only by a request that saw its flow id stored on an
 *   open attempt ([PaymentAttemptRepository.recordProviderPaymentId]).
 * - Once a flow id is stored, that flow is treated as payable, whether or not its
 *   secret reached a browser. Such an attempt is ended only by cancelling the flow
 *   and reading its final state; stock comes back only when that state is canceled.
 * - While the stored flow is not settled, no other flow is created for the attempt.
 * - An attempt with no stored flow can be closed outright: no secret of it can have
 *   left, because handing one out needs the stored id. A create answer that arrives
 *   after the close finds the attempt closed, hands nothing out and cancels its flow.
 */
@Service
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
class PaymentFlowCheckoutService(
    private val reservationService: CheckoutReservationService,
    private val paymentResultService: PaymentResultService,
    private val settlement: CheckoutSettlement,
    private val paymentAttemptRepository: PaymentAttemptRepository,
    private val orderRepository: OrderRepository,
    private val provider: PaymentFlowProvider,
    private val limiter: ProviderCallLimiter,
    private val properties: PayjpProperties
) {
    private val log = LoggerFactory.getLogger(javaClass)

    /**
     * A checkout whose key is new reserves an order; one whose key is stored continues
     * that attempt. While PAY.JP drains ([PayjpProperties.newCheckoutsEnabled] off), a
     * new key is refused, whatever its method, so a store already switched back to
     * the mock still says that payments are paused. Otherwise a new key must name
     * [PAYJP_PAYMENT_METHOD_ID]: a store built for the mock payment would open a
     * PAY.JP payment for a mock method. Both refusals come before anything is
     * reserved; a stored key continues as before, bound to its method by the request
     * fingerprint.
     */
    fun start(command: CheckoutCommand): PaymentFlowCheckout {
        admitCustomer(command.userId)
        val attempt = paymentAttemptRepository.findByIdempotencyKey(command.idempotencyKey)
            ?: run {
                if (!properties.newCheckoutsEnabled) throw NewPaymentsSuspendedException()
                if (command.paymentMethodId != PAYJP_PAYMENT_METHOD_ID) throw PaymentMethodProviderMismatchException()
                reserveOrAdopt(command)
            }
        val order = settlement.ownedOrder(command, attempt)
        if (attempt.provider != PaymentProvider.PAYJP) {
            // The key was opened with another provider. Continuing it here would
            // pay a second time for the same order.
            throw PaymentIdempotencyConflictException()
        }
        return continueAttempt(order, attempt)
    }

    /**
     * Hands the order's open flow out again, for a page that lost its client secret:
     * a reload, or the return from 3-D Secure, after which the customer may pay the
     * same flow with another card. The order's owner is the authority, as for
     * [start]; nothing new is bought, so neither the checkout key nor the request body
     * is needed. It continues as a repeated [start] does: through the hand-out fence
     * for a stored flow, and through the send claim for one not created yet.
     */
    fun resume(userId: Long, orderId: Long): PaymentFlowCheckout {
        admitCustomer(userId)
        val (order, attempt) = owned(userId, orderId)
        return continueAttempt(order, attempt)
    }

    private fun continueAttempt(order: Order, attempt: PaymentAttempt): PaymentFlowCheckout {
        if (attempt.status.isTerminal()) {
            return PaymentFlowCheckout.Settled(settlement.finalizeAndReport(order, attempt.status))
        }
        val flowId = attempt.externalPaymentId
            ?: return createFlow(order, attempt)
        return decide(order, attempt, flowId, handOut = true)
    }

    /**
     * The server's own lookup; never returns a client secret. Without a stored flow id
     * it looks for a flow whose create answer was lost ([findLostFlow]).
     */
    fun refresh(userId: Long, orderId: Long): PaymentFlowCheckout {
        admitCustomer(userId)
        val (order, attempt) = owned(userId, orderId)
        return lookUp(order, attempt, allowCancel = true)
    }

    /**
     * The automatic reconciliation of one attempt (ADR-004 B5), with no customer:
     *
     * - a settled attempt whose order was left in PAYMENT_PENDING (T2 recorded, T3
     *   failed) is finalised from the stored outcome, without asking the provider;
     * - a stored flow is looked up and decided as a status call decides it;
     * - without a flow id, a create whose answer was lost is looked for in the flow
     *   list (bounded like every scan), and adopted through the fence.
     *
     * Nothing is created or cancelled and no key is made. Time alone settles nothing,
     * and a settled attempt is never reopened.
     */
    fun reconcile(attemptId: Long): ReconcileOutcome {
        val attempt = paymentAttemptRepository.findById(attemptId)
            ?.takeIf { it.provider == PaymentProvider.PAYJP }
            ?: return ReconcileOutcome.NOT_OURS
        return lookUp(orderOf(attempt), attempt, allowCancel = false).toOutcome()
    }

    /**
     * For a webhook event about [flowId], after PAY.JP's copy of the event confirmed
     * it. The attempt holding the flow is reconciled as above. A flow that no attempt
     * holds may be the lost create of an open attempt: it is looked up, tied to the
     * attempt by the create key it carries, and adopted only through the checks and
     * the fence a create answer goes through, without handing anything out.
     */
    fun reconcileFlow(flowId: String): ReconcileOutcome {
        paymentAttemptRepository.findByProviderPaymentId(PaymentProvider.PAYJP, flowId)
            ?.let { return reconcile(requireNotNull(it.id)) }

        val flow = when (val lookup = provider.get(flowId)) {
            is PaymentFlowLookupResult.Found -> lookup.flow
            PaymentFlowLookupResult.Unavailable -> return ReconcileOutcome.UNDECIDED
        }
        val attempt = flow.metadataPaymentAttemptId?.toLongOrNull()
            ?.let(paymentAttemptRepository::findById)
            ?.takeIf { it.provider == PaymentProvider.PAYJP }
            // The attempt id alone repeats across databases; the create key does not.
            ?.takeIf { it.providerRequestKey != null && it.providerRequestKey == flow.metadataRequestKey }
            ?: return ReconcileOutcome.NOT_OURS
        if (attempt.externalPaymentId == flowId) return reconcile(requireNotNull(attempt.id))
        if (attempt.status.isTerminal() || attempt.externalPaymentId != null) {
            // A settled attempt never adopts a flow, and one that holds another flow
            // already has its payment.
            log.warn("Payment flow {} names attempt {}, which is settled or holds another flow; not adopted", flowId, attempt.id)
            return ReconcileOutcome.NOT_OURS
        }
        return adopt(orderOf(attempt), attempt, flow, handOut = false, allowCancel = false).toOutcome()
    }

    /**
     * An operator's check of an order's PAY.JP payment: the automatic reconciliation's
     * lookup, on request. It is how an attempt is recovered after its automatic checks
     * ran out, or when an operator wants it checked now. Counted against the order's
     * operator limit; it never creates, cancels or hands out anything, and it leaves the
     * automatic check count as it is.
     */
    fun reconcileForOperator(orderId: Long): PaymentFlowCheckout {
        val (order, attempt) = operatorOrder(orderId)
        return lookUp(order, attempt, allowCancel = false)
    }

    /**
     * An operator's closing of a PAY.JP payment left open (ADR-004 B1, #193): a flow
     * the customer left unpaid, or an attempt that was never sent. Neither ends on its
     * own, so a drain could not finish and the stock stayed held. It ends the checkout
     * exactly as the customer's [cancel] does: an attempt without a flow is closed
     * here, and a stored flow is cancelled at PAY.JP and decided by its final state,
     * so a payment that completed first is recorded as paid and stock comes back only
     * from `canceled`. Counted against the order's operator limit, shared with
     * [reconcileForOperator]; it never creates or hands out anything.
     */
    fun closeForOperator(orderId: Long): PaymentFlowCheckout {
        val (order, attempt) = operatorOrder(orderId)
        log.info("An operator closes the PAY.JP payment of order {} (attempt {})", orderId, attempt.id)
        return end(order, attempt)
    }

    private fun operatorOrder(orderId: Long): Pair<Order, PaymentAttempt> {
        if (!limiter.tryAcquire(ProviderCallLimit.OPERATOR_ORDER, orderId.toString())) {
            throw TooManyRequestsException()
        }
        val order = orderRepository.findById(orderId)
            ?: throw ResourceNotFoundException(ApiErrorCode.ORDER_NOT_FOUND)
        val attempt = paymentAttemptRepository.findByOrderId(orderId)
            ?.takeIf { it.provider == PaymentProvider.PAYJP }
            ?: throw ResourceNotFoundException(ApiErrorCode.ORDER_NOT_FOUND)
        return order to attempt
    }

    private fun lookUp(order: Order, attempt: PaymentAttempt, allowCancel: Boolean): PaymentFlowCheckout {
        if (attempt.status.isTerminal()) {
            return PaymentFlowCheckout.Settled(settlement.finalizeAndReport(order, attempt.status))
        }
        val flowId = attempt.externalPaymentId
            ?: return findLostFlow(order, attempt, allowCancel)
        return decide(order, attempt, flowId, handOut = false)
    }

    /**
     * Ends a checkout the customer abandons. The answer to the cancel request is not
     * trusted: a confirm may be racing it, so the flow's final state decides, and a
     * flow that turned out paid is recorded as paid.
     */
    fun cancel(userId: Long, orderId: Long): PaymentFlowCheckout {
        admitCustomer(userId)
        val (order, attempt) = owned(userId, orderId)
        return end(order, attempt)
    }

    private fun end(order: Order, attempt: PaymentAttempt): PaymentFlowCheckout {
        if (attempt.status.isTerminal()) {
            return PaymentFlowCheckout.Settled(settlement.finalizeAndReport(order, attempt.status))
        }
        val attemptId = requireNotNull(attempt.id)
        if (attempt.externalPaymentId == null && paymentAttemptRepository.closeWithoutProviderPayment(attemptId)) {
            return PaymentFlowCheckout.Settled(
                settlement.finalizeAndReport(order, PaymentAttemptStatus.FAILED)
            )
        }

        // Either a flow was stored, or the attempt was settled, by a concurrent
        // request after the read above.
        val current = paymentAttemptRepository.findById(attemptId)
            ?: error("Payment attempt $attemptId disappeared")
        if (current.status.isTerminal()) {
            return PaymentFlowCheckout.Settled(settlement.finalizeAndReport(order, current.status))
        }
        val flowId = current.externalPaymentId
            ?: return PaymentFlowCheckout.Pending(order)
        val answer = provider.cancel(flowId, cancelKey(attemptId))
        log.info("Cancel of payment flow {} for attempt {} answered {}; deciding from a lookup", flowId, attemptId, answer)
        return decide(order, current, flowId, handOut = false)
    }

    private fun reserveOrAdopt(command: CheckoutCommand): PaymentAttempt {
        paymentAttemptRepository.findByIdempotencyKey(command.idempotencyKey)?.let { return it }

        return try {
            when (val outcome = reservationService.reserve(command, PaymentProvider.PAYJP)) {
                is ReserveOutcome.Existing -> outcome.attempt
                is ReserveOutcome.Reserved ->
                    paymentAttemptRepository.findById(outcome.reservation.paymentAttemptId)
                        ?: error("Reserved attempt ${outcome.reservation.paymentAttemptId} disappeared")
            }
        } catch (conflict: DuplicateKeyException) {
            // A concurrent first request won the unique key; T1 rolled back,
            // including its stock. Adopt the winner, as CheckoutCoordinator does.
            val winner = paymentAttemptRepository.findByIdempotencyKey(command.idempotencyKey) ?: throw conflict
            log.info("The idempotency key was claimed concurrently; adopting stored attempt {}", winner.id)
            winner
        }
    }

    /**
     * Counted before the order is read, by the authenticated customer: a stranger's
     * calls never use up the owner's allowance.
     */
    private fun admitCustomer(userId: Long) {
        if (!limiter.tryAcquire(ProviderCallLimit.CUSTOMER, userId.toString())) {
            throw TooManyRequestsException()
        }
    }

    private fun orderOf(attempt: PaymentAttempt): Order {
        val orderId = requireNotNull(attempt.orderId) { "Payment attempt ${attempt.id} has no order" }
        return orderRepository.findById(orderId) ?: error("Order $orderId of attempt ${attempt.id} is missing")
    }

    private fun owned(userId: Long, orderId: Long): Pair<Order, PaymentAttempt> {
        val order = orderRepository.findByIdAndUserId(orderId, userId)
            ?: throw ResourceNotFoundException(ApiErrorCode.ORDER_NOT_FOUND)
        val attempt = paymentAttemptRepository.findByOrderId(orderId)
            ?.takeIf { it.provider == PaymentProvider.PAYJP }
            ?: throw ResourceNotFoundException(ApiErrorCode.ORDER_NOT_FOUND)
        return order to attempt
    }

    private fun createFlow(order: Order, attempt: PaymentAttempt): PaymentFlowCheckout {
        val attemptId = requireNotNull(attempt.id)
        // The key is recorded, with the first send time, before anything is sent,
        // and the claim admits one request at a time: a concurrent request finds
        // the send taken and waits for the outcome instead of sending too.
        val claim = paymentAttemptRepository.claimProviderRequest(attemptId, newRequestKey(attemptId))
        val current = claim.attempt
        if (current.status.isTerminal()) {
            return PaymentFlowCheckout.Settled(settlement.finalizeAndReport(order, current.status))
        }
        current.externalPaymentId?.let { return decide(order, current, it, handOut = true) }
        if (!claim.granted) {
            // Another request owns the send, the last answer must not be replayed,
            // or the provider may no longer keep the key (past 23 hours), where the
            // same key could create a second flow. Nothing is sent and no new key
            // is made: a lookup, reconciliation or a cancel resolves the attempt,
            // and its stock stays held until then.
            log.warn(
                "Create for attempt {} is not sent (state {}, first sent {}); stock stays held",
                attemptId,
                current.providerRequestState,
                current.providerRequestSentAt
            )
            return PaymentFlowCheckout.Pending(order)
        }

        val requestKey = requireNotNull(current.providerRequestKey)
        return when (
            val created = provider.create(
                CreatePaymentFlowRequest(
                    amountJpy = current.amountJpy,
                    idempotencyKey = requestKey,
                    orderId = requireNotNull(order.id),
                    paymentAttemptId = attemptId
                )
            )
        ) {
            is PaymentFlowCreateResult.Created -> adopt(order, current, created.flow, handOut = true)
            is PaymentFlowCreateResult.Unknown -> {
                // Recorded before anything is returned. A late answer or another
                // request cannot undo a block: nothing moves a row out of BLOCKED.
                if (created.sameKeyResendable) {
                    paymentAttemptRepository.markProviderRequestResendable(attemptId)
                } else {
                    paymentAttemptRepository.blockProviderRequest(attemptId)
                }
                log.warn(
                    "Create for attempt {} has no known outcome (same key resendable: {}); stock stays held",
                    attemptId,
                    created.sameKeyResendable
                )
                PaymentFlowCheckout.Pending(order)
            }
            is PaymentFlowCreateResult.Rejected -> closeRejected(order, current, created.code)
        }
    }

    /**
     * Finds a flow created for this attempt whose answer never arrived (ADR-004 B2,
     * unknown creation). The provider cannot filter on metadata, so up to
     * [LOST_FLOW_SCAN_PAGES] pages of flows are read, newest first, and matched on the
     * create key the flow carries. Exactly one match is checked like any other flow
     * and stored through the same fence as a create answer; none, several, or one that
     * fails a check changes nothing. A settled attempt never gets here, so nothing is
     * reopened. The scan runs at most [ProviderCallLimit.FLOW_SCAN] times a minute per
     * attempt, whoever asks.
     */
    private fun findLostFlow(order: Order, attempt: PaymentAttempt, allowCancel: Boolean): PaymentFlowCheckout {
        // Never sent: there is nothing to find.
        val requestKey = attempt.providerRequestKey ?: return PaymentFlowCheckout.Pending(order)
        if (!limiter.tryAcquire(ProviderCallLimit.FLOW_SCAN, requireNotNull(attempt.id).toString())) {
            log.info("The flow list was scanned for attempt {} within this minute; not again yet", attempt.id)
            return PaymentFlowCheckout.Pending(order)
        }
        val matches = mutableListOf<PaymentFlowSnapshot>()
        val seen = mutableSetOf<String>()
        var after: String? = null
        for (page in 1..LOST_FLOW_SCAN_PAGES) {
            val listed = provider.listFlows(after) as? PaymentFlowPageResult.Found
                ?: return PaymentFlowCheckout.Pending(order)
            // A page that promises more but holds nothing, or repeats a flow, cannot
            // be paged through: nothing found in it is trusted to be the only match.
            if ((listed.hasMore && listed.flows.isEmpty()) || listed.flows.any { !seen.add(it.id) }) {
                log.error("The payment flow list for attempt {} could not be paged through; nothing adopted", attempt.id)
                return PaymentFlowCheckout.Pending(order)
            }
            matches += listed.flows.filter { it.metadataRequestKey == requestKey }
            if (!listed.hasMore) break
            after = listed.flows.last().id
        }
        return when (matches.size) {
            0 -> {
                log.info("No payment flow for attempt {} in the newest {} pages", attempt.id, LOST_FLOW_SCAN_PAGES)
                PaymentFlowCheckout.Pending(order)
            }
            1 -> adopt(order, attempt, matches.single(), handOut = false, allowCancel = allowCancel)
            else -> {
                log.error("{} payment flows carry the create key of attempt {}; left for an operator", matches.size, attempt.id)
                PaymentFlowCheckout.Pending(order)
            }
        }
    }

    /**
     * Closes an attempt whose create was refused. A refused re-send says nothing about
     * a flow the lost original may have created, and closing is still safe: no flow id
     * is stored, so no `client_secret` of that flow can have left the server, and a
     * closed attempt never adopts one later (B2). Nobody can pay such a flow.
     */
    private fun closeRejected(order: Order, attempt: PaymentAttempt, code: String?): PaymentFlowCheckout {
        val attemptId = requireNotNull(attempt.id)
        log.error("Create for attempt {} was refused by the provider ({}); closing the attempt", attemptId, code)
        if (paymentAttemptRepository.closeWithoutProviderPayment(attemptId)) {
            return PaymentFlowCheckout.Settled(
                settlement.finalizeAndReport(order, PaymentAttemptStatus.FAILED)
            )
        }
        val current = paymentAttemptRepository.findById(attemptId) ?: error("Payment attempt $attemptId disappeared")
        if (current.status.isTerminal()) {
            return PaymentFlowCheckout.Settled(settlement.finalizeAndReport(order, current.status))
        }
        val flowId = current.externalPaymentId ?: return PaymentFlowCheckout.Pending(order)
        return decide(order, current, flowId, handOut = false)
    }

    /**
     * Stores a created or found flow through the fence. [allowCancel] is false for the
     * automatic paths, which send nothing: a flow that arrives for an attempt closed in
     * the meantime is then left as it is. Its secret never left the server, so nobody
     * can pay it.
     */
    private fun adopt(
        order: Order,
        attempt: PaymentAttempt,
        flow: PaymentFlowSnapshot,
        handOut: Boolean,
        allowCancel: Boolean = true
    ): PaymentFlowCheckout {
        val attemptId = requireNotNull(attempt.id)
        val problems = PaymentFlowVerification.mismatches(flow, attempt, expectedFlowId = null, provider.liveMode)
        if (problems.isNotEmpty()) {
            log.error("Created payment flow {} for attempt {} failed the checks {}; not recorded", flow.id, attemptId, problems)
            return PaymentFlowCheckout.Pending(order)
        }

        val record = paymentAttemptRepository.recordProviderPaymentId(attemptId, flow.id)
        return when (record.outcome) {
            ProviderPaymentIdOutcome.RECORDED, ProviderPaymentIdOutcome.ALREADY_RECORDED -> {
                val secret = flow.clientSecret
                if (flow.status.isPayableInBrowser() && (secret != null || !handOut)) {
                    PaymentFlowCheckout.AwaitingPayment(order, flow.id, secret.takeIf { handOut })
                } else {
                    // Only a server lookup decides anything but "pay now".
                    decide(order, record.attempt, flow.id, handOut)
                }
            }
            ProviderPaymentIdOutcome.CONFLICT -> {
                log.error(
                    "Attempt {} already holds another payment flow; flow {} is not handed out",
                    attemptId,
                    flow.id
                )
                PaymentFlowCheckout.Pending(order)
            }
            ProviderPaymentIdOutcome.CLOSED -> {
                // A late answer for an attempt closed in the meantime. Its secret
                // never left the server; the flow is cancelled so it does not linger.
                if (allowCancel) {
                    val answer = provider.cancel(flow.id, cancelKey(attemptId))
                    log.warn("Payment flow {} arrived after attempt {} was closed; cancel answered {}", flow.id, attemptId, answer)
                } else {
                    log.warn("Payment flow {} arrived after attempt {} was closed; left unpaid, not cancelled", flow.id, attemptId)
                }
                PaymentFlowCheckout.Settled(settlement.finalizeAndReport(order, record.attempt.status))
            }
        }
    }

    private fun decide(order: Order, attempt: PaymentAttempt, flowId: String, handOut: Boolean): PaymentFlowCheckout {
        val flow = when (val lookup = provider.get(flowId)) {
            is PaymentFlowLookupResult.Found -> lookup.flow
            PaymentFlowLookupResult.Unavailable -> return PaymentFlowCheckout.Pending(order)
        }
        val problems = PaymentFlowVerification.mismatches(flow, attempt, expectedFlowId = flowId, provider.liveMode)
        if (problems.isNotEmpty()) {
            log.error("Payment flow {} for attempt {} failed the checks {}; nothing changed", flowId, attempt.id, problems)
            return PaymentFlowCheckout.Pending(order)
        }

        return when (flow.status) {
            PaymentFlowStatus.SUCCEEDED -> settle(order, attempt, ChargePaymentStatus.SUCCESS, flowId)
            PaymentFlowStatus.CANCELED -> settle(order, attempt, ChargePaymentStatus.FAILED, flowId)
            PaymentFlowStatus.REQUIRES_PAYMENT_METHOD,
            PaymentFlowStatus.REQUIRES_CONFIRMATION,
            PaymentFlowStatus.REQUIRES_ACTION -> {
                // Not settled: requires_payment_method included, since the customer
                // can confirm again with another card. Stock stays held.
                val secret = if (handOut) flow.clientSecret else null
                PaymentFlowCheckout.AwaitingPayment(order, flowId, secret)
            }
            PaymentFlowStatus.PROCESSING -> PaymentFlowCheckout.Pending(order)
            PaymentFlowStatus.REQUIRES_CAPTURE, PaymentFlowStatus.UNKNOWN -> {
                // Flows are created with automatic capture, so neither is expected.
                // Nothing is captured or released automatically.
                log.error("Payment flow {} for attempt {} is {}; left for an operator", flowId, attempt.id, flow.status)
                PaymentFlowCheckout.Pending(order)
            }
        }
    }

    private fun settle(
        order: Order,
        attempt: PaymentAttempt,
        status: ChargePaymentStatus,
        flowId: String
    ): PaymentFlowCheckout {
        val applied = paymentResultService.record(requireNotNull(attempt.id), ChargePaymentResult(status, flowId))
        return PaymentFlowCheckout.Settled(settlement.finalizeAndReport(order, applied.attempt.status))
    }

    private fun PaymentFlowCheckout.toOutcome(): ReconcileOutcome = when (this) {
        is PaymentFlowCheckout.Settled -> ReconcileOutcome.SETTLED
        is PaymentFlowCheckout.AwaitingPayment -> ReconcileOutcome.OPEN
        is PaymentFlowCheckout.Pending -> ReconcileOutcome.UNDECIDED
    }

    /**
     * The attempt id keeps the key readable for an operator; the random part keeps it
     * unique across databases sharing one provider account (a local database that was
     * reset reuses attempt ids). Only the first stored key is ever used.
     */
    private fun newRequestKey(attemptId: Long): String = "ec-pa-$attemptId-${UUID.randomUUID()}"

    private fun cancelKey(attemptId: Long): String = "ec-pc-$attemptId-${UUID.randomUUID()}"

    private companion object {
        /** 100 flows a page: a bounded look-back, at most three requests per status call. */
        const val LOST_FLOW_SCAN_PAGES = 3
    }
}

/** What a payment-flow checkout call decided. */
sealed interface PaymentFlowCheckout {
    val order: Order

    /**
     * The flow is open and the customer pays it in the browser. [clientSecret] is set
     * only for the request that may hand it out (start); a status lookup never carries it.
     */
    data class AwaitingPayment(
        override val order: Order,
        val paymentFlowId: String,
        val clientSecret: ClientSecret?
    ) : PaymentFlowCheckout

    /** The payment is settled and the order has left PAYMENT_PENDING. */
    data class Settled(val result: CheckoutResult) : PaymentFlowCheckout {
        override val order: Order get() = result.order
    }

    /** No decision yet. The order stays reserved and keeps its stock. */
    data class Pending(override val order: Order) : PaymentFlowCheckout
}
