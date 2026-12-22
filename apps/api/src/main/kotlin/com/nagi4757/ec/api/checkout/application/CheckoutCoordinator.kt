package com.nagi4757.ec.api.checkout.application

import com.nagi4757.ec.api.common.error.PaymentIdempotencyConflictException
import com.nagi4757.ec.api.common.error.PaymentMethodProviderMismatchException
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.payment.application.ChargePaymentRequest
import com.nagi4757.ec.api.payment.application.ChargePaymentResult
import com.nagi4757.ec.api.payment.application.ChargePaymentStatus
import com.nagi4757.ec.api.payment.application.PaymentGateway
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.ObjectProvider
import org.springframework.dao.DuplicateKeyException
import org.springframework.stereotype.Service

/**
 * Drives a checkout across three transactions and one external call.
 *
 * This class holds no transaction of its own. The gateway call must not sit inside
 * one, and the three steps must commit independently so that a later failure cannot
 * roll back an earlier fact. Each step lives in its own bean so the boundaries go
 * through the Spring proxy rather than being lost to self-invocation.
 *
 *   T1 reserve  -> locks the customer, holds stock, writes the order and attempt
 *   charge      -> no transaction
 *   T2 record   -> the payment outcome is made durable on its own
 *   T3 finalize -> the order leaves PAYMENT_PENDING
 *   T4 cleanup  -> the reserved cart lines are subtracted, best effort
 *
 * Every checkout goes through T1, including a retry, because T1 holds the per-user
 * lock that decides whether a charge may start at all. A client-side guard cannot
 * do that job: a second tab, a browser without session storage, or a direct API call
 * would all bypass it.
 *
 * ## Known limitation: a crash between T3 and T4 leaves a stale cart
 *
 * T4 runs only when T3 was the call that moved the order, because subtracting cart
 * quantities is not idempotent. If the process dies after T3 commits but before T4
 * runs, a retry finds the order already finalised, skips T4, and the reserved lines
 * stay in the cart.
 *
 * Payment and order correctness are unaffected: the charge is recorded, the order is
 * confirmed, and the stock is right. Only the customer's cart shows lines they have
 * already bought, which they can remove.
 *
 * This is preferred over the alternative. Running T4 on every retry would subtract
 * the same quantities twice and silently delete items the customer added after
 * checking out. Closing the gap properly needs a cleanup marker or an outbox, which
 * is deliberately out of scope for this phase and recorded as future work.
 */
@Service
class CheckoutCoordinator(
    private val reservationService: CheckoutReservationService,
    private val paymentResultService: PaymentResultService,
    private val settlement: CheckoutSettlement,
    private val paymentAttemptRepository: PaymentAttemptRepository,
    /**
     * Bound only with `app.payment.provider=mock`. With PAY.JP the customer pays in
     * the browser and the controller never calls this class.
     */
    private val paymentGateways: ObjectProvider<PaymentGateway>
) {
    private val log = LoggerFactory.getLogger(javaClass)

    fun checkout(command: CheckoutCommand): CheckoutResult {
        // Checked before T1, so no stock is ever reserved for a charge nobody can make.
        checkNotNull(paymentGateways.ifAvailable) { "The gateway checkout needs app.payment.provider=mock" }
        val existing = paymentAttemptRepository.findByIdempotencyKey(command.idempotencyKey)
        if (existing != null) {
            return resume(command, existing)
        }
        // A new key for the PAY.JP method: the store was built for PAY.JP, and this API
        // runs the mock. Refused before T1, so nothing is reserved. Other unknown
        // methods keep reaching the gateway, which answers FAILED.
        if (command.paymentMethodId == PAYJP_PAYMENT_METHOD_ID) {
            throw PaymentMethodProviderMismatchException()
        }

        val outcome = try {
            reservationService.reserve(command)
        } catch (conflict: DuplicateKeyException) {
            // A concurrent first request won the unique constraint. Our whole
            // reservation rolled back, including the stock it took, so the only thing
            // left to do is adopt the winner's attempt. The reload happens here,
            // outside any transaction, rather than being papered over inside T1.
            log.info("Idempotency key {} was claimed concurrently; adopting stored attempt", command.idempotencyKey)
            val winner = paymentAttemptRepository.findByIdempotencyKey(command.idempotencyKey)
                ?: throw conflict
            return resume(command, winner)
        }

        return when (outcome) {
            // T1 found this customer's own unsettled attempt under the lock. It is the
            // same key, so this request continues it instead of starting a second one.
            is ReserveOutcome.Existing -> resume(command, outcome.attempt)
            is ReserveOutcome.Reserved -> drive(
                command = command,
                attemptId = outcome.reservation.paymentAttemptId,
                amountJpy = outcome.reservation.amountJpy,
                order = outcome.reservation.order
            )
        }
    }

    /**
     * Continues a checkout that already has an attempt, once
     * [CheckoutSettlement.ownedOrder] has accepted this request for it.
     */
    private fun resume(command: CheckoutCommand, attempt: PaymentAttempt): CheckoutResult {
        val order = settlement.ownedOrder(command, attempt)
        if (attempt.provider != PaymentProvider.MOCK) {
            // An attempt opened with a browser-paid provider may have a payable flow.
            // Charging it here, or settling it from this gateway's answer, could
            // return its stock while that flow can still be paid.
            throw PaymentIdempotencyConflictException()
        }

        if (attempt.status.isTerminal()) {
            // The charge is settled, so the gateway is not called again. Finalisation
            // still runs: a previous call may have died between T2 and T3, leaving a
            // paid order stuck in PAYMENT_PENDING. It is idempotent, so on an ordinary
            // replay it changes nothing and the cart is left alone.
            return settlement.finalizeAndReport(order, attempt.status)
        }

        // PENDING or TIMEOUT. The gateway is idempotent for this key, so re-driving
        // it replays the original result rather than charging again. This is the only
        // way a payment that was charged but never recorded gets resolved.
        return drive(
            command = command,
            attemptId = requireNotNull(attempt.id),
            amountJpy = attempt.amountJpy,
            order = order
        )
    }

    private fun drive(
        command: CheckoutCommand,
        attemptId: Long,
        amountJpy: Long,
        order: Order
    ): CheckoutResult {
        val chargeResult = paymentGateways.getObject().charge(
            ChargePaymentRequest(
                amountJpy = amountJpy,
                paymentMethodId = command.paymentMethodId,
                idempotencyKey = command.idempotencyKey
            )
        )

        val applied = paymentResultService.record(attemptId, usableResult(chargeResult, attemptId))

        return settlement.finalizeAndReport(order, applied.attempt.status)
    }

    /**
     * A SUCCESS without the provider's reference is not something we can act on: there
     * would be nothing to reconcile against and nothing to refund. Rather than record
     * an untraceable success, the attempt is left unsettled so the same key can
     * resolve it later. The stock stays held and the order stays reserved, which is
     * the same position a timeout leaves us in.
     */
    private fun usableResult(result: ChargePaymentResult, attemptId: Long): ChargePaymentResult {
        if (result.status == ChargePaymentStatus.SUCCESS && result.externalPaymentId.isNullOrBlank()) {
            log.error(
                "Gateway reported SUCCESS without an external payment id for attempt {}; " +
                    "treating the charge as unresolved so it can be reconciled",
                attemptId
            )
            return ChargePaymentResult(ChargePaymentStatus.TIMEOUT)
        }
        return result
    }
}
