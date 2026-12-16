package com.nagi4757.ec.api.checkout.application

import com.nagi4757.ec.api.common.error.PaymentIdempotencyConflictException
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.order.domain.repository.OrderRepository
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import org.slf4j.LoggerFactory
import org.springframework.stereotype.Service

/**
 * The steps every checkout shares, whichever way the payment is taken: deciding
 * whether a stored attempt may be continued by this request, and T3 / T4 once its
 * outcome is known. No transaction of its own; T3 and T4 keep theirs.
 */
@Service
class CheckoutSettlement(
    private val orderRepository: OrderRepository,
    private val finalizeService: CheckoutFinalizeService,
    private val cartSnapshotCleaner: CartSnapshotCleaner
) {
    private val log = LoggerFactory.getLogger(javaClass)

    /**
     * The order behind a stored attempt, once this request is allowed to continue it.
     *
     * Ownership is checked before anything about the order is read into a response.
     * An idempotency key is guessable, and a key belonging to another customer must
     * never expose their order, address or items. This is reported as a plain conflict
     * so the response cannot be used to probe for valid keys.
     *
     * The line items are taken from the stored order snapshot, never from the live
     * cart: by this point the cart may have been trimmed by a successful checkout, or
     * changed by the customer while the payment was in flight, so it no longer
     * describes the request this key stands for.
     *
     * The payment method and shipping address come from the incoming request. A
     * change to either is a different purchase, and reusing the key for it must be
     * refused rather than quietly charged against the original order.
     */
    fun ownedOrder(command: CheckoutCommand, attempt: PaymentAttempt): Order {
        val orderId = requireNotNull(attempt.orderId) {
            "Payment attempt ${attempt.id} has no order; it was not created by checkout"
        }
        val order = orderRepository.findById(orderId)
            ?: error("Order $orderId referenced by attempt ${attempt.id} is missing")

        if (order.userId != command.userId) {
            log.warn(
                "User {} presented idempotency key belonging to another account; refusing",
                command.userId
            )
            throw PaymentIdempotencyConflictException()
        }

        val fingerprint = CheckoutRequestFingerprint.from(
            userId = command.userId,
            currency = CHECKOUT_CURRENCY,
            paymentMethodId = command.paymentMethodId,
            shippingAddress = command.shippingAddress,
            lines = order.toLineSnapshots()
        )
        if (fingerprint != attempt.requestFingerprint) {
            throw PaymentIdempotencyConflictException()
        }
        return order
    }

    /**
     * T3, and T4 when T3 was the call that moved the order.
     *
     * Cleanup hangs off [FinalizeOutcome.changed] rather than off the payment result,
     * because subtracting cart quantities is not idempotent: running it on a replay
     * would take the same quantities twice and remove lines the customer added after
     * checking out.
     */
    fun finalizeAndReport(order: Order, settledStatus: PaymentAttemptStatus): CheckoutResult {
        val finalized = finalizeService.finalize(
            orderId = requireNotNull(order.id),
            attemptStatus = settledStatus
        )

        if (finalized.changed && settledStatus == PaymentAttemptStatus.SUCCESS) {
            cartSnapshotCleaner.removeReservedLines(order)
        }

        return CheckoutResult(order = finalized.order, outcome = settledStatus.toOutcome())
    }

    private fun PaymentAttemptStatus.toOutcome(): CheckoutOutcome = when (this) {
        PaymentAttemptStatus.SUCCESS -> CheckoutOutcome.PAID
        PaymentAttemptStatus.DECLINED -> CheckoutOutcome.DECLINED
        PaymentAttemptStatus.FAILED -> CheckoutOutcome.FAILED
        PaymentAttemptStatus.TIMEOUT, PaymentAttemptStatus.PENDING -> CheckoutOutcome.PENDING_CONFIRMATION
    }
}
