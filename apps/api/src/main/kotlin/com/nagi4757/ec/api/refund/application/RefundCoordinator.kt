package com.nagi4757.ec.api.refund.application

import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.RefundIdempotencyConflictException
import com.nagi4757.ec.api.common.error.RefundNotEligibleException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.common.error.TooManyRequestsException
import com.nagi4757.ec.api.order.domain.repository.OrderRepository
import com.nagi4757.ec.api.payment.application.PaymentGateway
import com.nagi4757.ec.api.payment.application.ReconcileOutcome
import com.nagi4757.ec.api.payment.application.RefundPaymentRequest
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.refund.domain.model.RefundAttempt
import com.nagi4757.ec.api.refund.domain.model.RefundAttemptStatus
import com.nagi4757.ec.api.refund.domain.repository.RefundAttemptRepository
import org.slf4j.LoggerFactory
import org.springframework.dao.DuplicateKeyException
import org.springframework.stereotype.Service

/**
 * Drives a refund across three transactions and one external call.
 *
 * This class holds no transaction of its own. The provider call must not sit inside
 * one, and the three steps must commit independently so a later failure cannot roll
 * back an earlier fact. Each step is its own bean so the boundaries go through the
 * Spring proxy rather than being lost to self-invocation.
 *
 *   R1 start    locks the order, checks eligibility, opens a refund attempt
 *   refund      runs outside every transaction
 *   R2 record   makes the refund outcome durable on its own
 *   R3 finalize cancels the order and restores stock, or puts it back
 *
 * Every new refund goes through R1, which holds the order lock. A customer request
 * and an operator request therefore contend for the same row, and only one of them
 * can start a refund.
 *
 * ## Where the provider's idempotency key comes from
 *
 * Always from the persisted [RefundAttempt], never from the request. For a new
 * refund the two are the same value, so nothing changes there. What it buys is
 * [reconcile]: a caller who has lost the original key can still resume the refund,
 * because the key the provider sees is read back from the row rather than supplied.
 * The alternatives were both worse -- handing the stored key back to the client
 * makes it a guessable handle on someone's refund, and attaching a fresh key to an
 * existing attempt breaks the very contract the key exists to uphold.
 *
 * ## Which provider returns the money
 *
 * The provider the charge was made with, as stored on it ([RefundRouting]). A mock
 * charge goes to the [PaymentGateway] as before: an UNKNOWN refund is re-driven with
 * the same idempotency key, which the mock answers by replaying its stored result.
 * A PAY.JP charge goes to [PaymentFlowRefundService], which resolves an unknown
 * refund by looking it up (by id, or on its flow by our metadata) and re-sends only
 * when the provider's answer allows it (ADR-004 B4). A refund whose provider is not
 * configured is never sent anywhere: R1 refuses a new one, and an existing one
 * stays as it is.
 *
 * A retry or a reconcile of a PAY.JP refund counts against the customer's limit, or
 * the order's for an operator, before anything is sent ([PaymentFlowRefundService.admitsCustomer]).
 * The automatic reconciliation ([reconcileAutomatically]) only looks up.
 */
@Service
class RefundCoordinator(
    private val requestService: RefundRequestService,
    private val reconcileService: RefundReconcileService,
    private val resultService: RefundResultService,
    private val finalizeService: RefundFinalizeService,
    private val refundAttemptRepository: RefundAttemptRepository,
    private val paymentAttemptRepository: PaymentAttemptRepository,
    private val orderRepository: OrderRepository,
    private val refundRouting: RefundRouting
) {
    private val log = LoggerFactory.getLogger(javaClass)

    fun refund(command: RefundCommand): RefundResult {
        val existing = refundAttemptRepository.findByIdempotencyKey(command.idempotencyKey)
        if (existing != null) {
            return resume(command, existing)
        }

        val started = try {
            requestService.start(command)
        } catch (conflict: DuplicateKeyException) {
            // A concurrent first request won the unique key. Our transaction rolled
            // back, including the REFUND_PENDING transition, so the only thing left
            // is to adopt the winner's attempt. Reloaded here, outside any
            // transaction, rather than being papered over inside R1.
            log.info("Refund for order {} was claimed concurrently; adopting stored attempt", command.orderId)
            val winner = refundAttemptRepository.findByIdempotencyKey(command.idempotencyKey)
                ?: throw conflict
            return resume(command, winner)
        }

        return when (started) {
            is RefundStartOutcome.Existing -> resume(command, started.attempt)
            // R1 opens one refund per order, so a new one needs no further limit.
            is RefundStartOutcome.Started -> drive(started.attempt, Caller.NewRefund)
        }
    }

    /**
     * Resumes the refund an order already has, without a client key.
     *
     * This is recovery, not a new request: it never opens an attempt, and when the
     * order has none it says so rather than starting one. An order sitting in
     * REFUND_PENDING with no attempt behind it is broken data, and cancelling it on
     * that basis would return goods for money nobody can show was refunded.
     */
    fun reconcile(command: RefundReconcileCommand): RefundResult {
        // Ownership is checked inside, under the order lock.
        val attempt = reconcileService.load(command)
            ?: throw RefundNotEligibleException()

        return continueAttempt(attempt, Caller.of(command.userId))
    }

    /**
     * The automatic reconciliation of one refund attempt (ADR-004 B5), with no caller.
     *
     * - A settled attempt whose order was left in REFUND_PENDING (R2 recorded, R3
     *   failed) is finalised from the stored outcome, without asking the provider.
     * - An unsettled PAY.JP refund is looked up by its id, or on its flow by our
     *   metadata ([PaymentFlowRefundService.lookUp]).
     *
     * Nothing is sent, not even with the stored key, and time alone fails nothing.
     * A refund of a mock charge is left to its own retries.
     */
    fun reconcileAutomatically(refundAttemptId: Long): ReconcileOutcome {
        val attempt = refundAttemptRepository.findById(refundAttemptId) ?: return ReconcileOutcome.NOT_OURS
        val charge = paymentAttemptRepository.findById(attempt.paymentAttemptId)
        if (charge?.provider != PaymentProvider.PAYJP) return ReconcileOutcome.NOT_OURS
        checkFingerprint(attempt)
        if (attempt.status.isTerminal()) return finalizeAndReport(attempt).toReconcileOutcome()

        val refunds = refundRouting.paymentFlowRefunds()
        if (refunds == null) {
            log.error("Refund attempt {} reverses a PAY.JP charge, but PAY.JP is not configured; not looked up", attempt.id)
            return ReconcileOutcome.UNDECIDED
        }
        return finalizeAndReport(refunds.lookUp(attempt, resolveCharge(attempt))).toReconcileOutcome()
    }

    /**
     * Continues a refund that already has an attempt.
     *
     * Ownership is checked before anything about the order is read into a response:
     * an idempotency key is guessable, and one belonging to another customer must
     * never expose their order.
     */
    private fun resume(command: RefundCommand, attempt: RefundAttempt): RefundResult {
        val order = orderRepository.findById(attempt.orderId)
            ?: error("Order ${attempt.orderId} referenced by refund ${attempt.id} is missing")

        if (command.userId != null && order.userId != command.userId) {
            log.warn("User {} presented a refund key belonging to another account; refusing", command.userId)
            throw RefundIdempotencyConflictException()
        }
        if (attempt.orderId != command.orderId) {
            throw RefundIdempotencyConflictException()
        }

        return continueAttempt(attempt, Caller.of(command.userId))
    }

    /**
     * The shared tail of every path that acts on an attempt that already exists,
     * whether a keyed retry or a reconciliation reached it.
     */
    private fun continueAttempt(attempt: RefundAttempt, caller: Caller): RefundResult {
        checkFingerprint(attempt)

        if (attempt.status.isTerminal()) {
            // Settled, so the provider is not called again. Finalisation still runs:
            // a previous call may have died between R2 and R3, leaving a refunded
            // order stuck in REFUND_PENDING. It is idempotent, so an ordinary replay
            // changes nothing, and a stale attempt is turned away by R3 itself.
            return finalizeAndReport(attempt)
        }

        // PENDING or UNKNOWN: the refund may not have been issued, or its outcome was
        // never learned. Re-driving with the same key is how it gets resolved.
        return drive(attempt, caller)
    }

    /**
     * Recompute the fingerprint from what is persisted now and compare it with what
     * was stored when the refund opened. Storing it without ever checking it would
     * document an invariant nothing enforces; this is the check that makes a key
     * describing a different charge or amount fail closed.
     */
    private fun checkFingerprint(attempt: RefundAttempt) {
        val expected = RefundRequestFingerprint.from(
            orderId = attempt.orderId,
            paymentAttemptId = attempt.paymentAttemptId,
            amountJpy = attempt.amountJpy
        )
        if (expected != attempt.requestFingerprint) {
            log.warn("Refund attempt {} no longer matches its stored fingerprint; refusing", attempt.id)
            throw RefundIdempotencyConflictException()
        }
    }

    private fun drive(attempt: RefundAttempt, caller: Caller): RefundResult {
        val charge = resolveCharge(attempt)
        if (charge.provider == PaymentProvider.PAYJP) {
            val refunds = refundRouting.paymentFlowRefunds()
            if (refunds == null) {
                // Never the mock gateway: it would report a refund nobody made.
                log.error("Refund attempt {} reverses a PAY.JP charge, but PAY.JP is not configured; nothing sent", attempt.id)
                return finalizeAndReport(attempt)
            }
            val admitted = when (caller) {
                Caller.NewRefund -> true
                is Caller.Customer -> refunds.admitsCustomer(caller.userId)
                Caller.Operator -> refunds.admitsOperator(attempt.orderId)
            }
            if (!admitted) throw TooManyRequestsException()
            return finalizeAndReport(refunds.drive(attempt, charge))
        }

        val paymentGateway = refundRouting.paymentGateway()
        if (paymentGateway == null) {
            log.error("Refund attempt {} reverses a mock charge, but the mock is not configured; nothing sent", attempt.id)
            return finalizeAndReport(attempt)
        }
        val result = paymentGateway.refund(
            RefundPaymentRequest(
                // Both come from the charge this refund was opened against, never
                // from the request and never from a fresh search.
                externalPaymentId = requireNotNull(charge.externalPaymentId),
                amountJpy = charge.amountJpy,
                // The stored key, not the request's. They are the same value for a
                // keyed retry; for a reconciliation there is no request key at all,
                // and re-driving under a different one would let the provider treat
                // the resumed refund as a second refund.
                idempotencyKey = attempt.idempotencyKey
            )
        )

        val applied = resultService.record(requireNotNull(attempt.id), result)

        return finalizeAndReport(applied.attempt)
    }

    /**
     * The charge this refund was opened against, resolved through the id the attempt
     * stored rather than by searching the order again.
     *
     * Searching would let the charge being reversed drift away from the one R1
     * recorded -- a different row could sort first, or the order could acquire
     * another settled charge. Every property the refund depends on is re-checked
     * here, so a mismatch stops the refund instead of returning money against the
     * wrong payment.
     */
    private fun resolveCharge(attempt: RefundAttempt): PaymentAttempt {
        val charge = paymentAttemptRepository.findById(attempt.paymentAttemptId)
            ?: throw ResourceNotFoundException(ApiErrorCode.ORDER_NOT_FOUND)

        check(charge.orderId == attempt.orderId) {
            "Refund ${attempt.id} points at charge ${charge.id}, which belongs to order ${charge.orderId}"
        }
        check(charge.status == PaymentAttemptStatus.SUCCESS) {
            "Refund ${attempt.id} points at charge ${charge.id}, which is ${charge.status}"
        }
        check(!charge.externalPaymentId.isNullOrBlank()) {
            "Charge ${charge.id} is SUCCESS without an external payment id"
        }
        check(charge.amountJpy == attempt.amountJpy) {
            "Refund ${attempt.id} was opened for ${attempt.amountJpy} but charge ${charge.id} took ${charge.amountJpy}"
        }

        return charge
    }

    private fun finalizeAndReport(attempt: RefundAttempt): RefundResult {
        val finalized = finalizeService.finalize(attempt)

        return RefundResult(order = finalized.order, outcome = attempt.status.toOutcome())
    }

    private fun RefundResult.toReconcileOutcome(): ReconcileOutcome = when (outcome) {
        RefundOutcome.REFUNDED, RefundOutcome.FAILED -> ReconcileOutcome.SETTLED
        RefundOutcome.PENDING_CONFIRMATION -> ReconcileOutcome.UNDECIDED
    }

    /** Who asked an existing refund to continue; decides which limit it counts against. */
    private sealed interface Caller {
        data object NewRefund : Caller
        data class Customer(val userId: Long) : Caller
        data object Operator : Caller

        companion object {
            fun of(userId: Long?): Caller = userId?.let(::Customer) ?: Operator
        }
    }

    private fun RefundAttemptStatus.toOutcome(): RefundOutcome = when (this) {
        RefundAttemptStatus.REFUNDED -> RefundOutcome.REFUNDED
        RefundAttemptStatus.FAILED -> RefundOutcome.FAILED
        RefundAttemptStatus.UNKNOWN, RefundAttemptStatus.PENDING -> RefundOutcome.PENDING_CONFIRMATION
    }
}
