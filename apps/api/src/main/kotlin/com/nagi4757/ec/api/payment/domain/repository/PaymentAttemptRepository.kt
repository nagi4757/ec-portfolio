package com.nagi4757.ec.api.payment.domain.repository

import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider

interface PaymentAttemptRepository {
    /**
     * Inserts a pending attempt. The unique constraint on the idempotency key is the
     * authority for concurrent first requests: the loser's insert fails and its
     * surrounding transaction rolls back, leaving exactly one attempt.
     */
    fun createPending(
        idempotencyKey: String,
        requestFingerprint: String,
        amountJpy: Long,
        orderId: Long,
        provider: PaymentProvider = PaymentProvider.MOCK
    ): PaymentAttempt

    fun findByIdempotencyKey(idempotencyKey: String): PaymentAttempt?

    /**
     * The charge a refund recorded when it started.
     *
     * A refund resolves its charge through this stored id rather than by searching
     * the order again, so the charge it reverses is always the one it was opened
     * against.
     */
    fun findById(id: Long): PaymentAttempt?

    /**
     * The user's unsettled attempt, if any.
     *
     * PENDING and TIMEOUT both mean "a charge may be in flight". Starting a second
     * checkout while one exists risks charging the customer twice, so callers use
     * this to refuse or resume instead.
     *
     * Only meaningful while the caller holds the user lock taken in T1; without it
     * two requests can both read "no active attempt".
     */
    fun findActiveByUserId(userId: Long): PaymentAttempt?

    /**
     * The settled successful charge for an order, if one exists.
     *
     * The refund amount and the provider's payment reference are read from here and
     * never from the request: a client must not be able to choose how much it is
     * refunded, or which charge is reversed.
     */
    fun findSuccessfulByOrderId(orderId: Long): PaymentAttempt?

    /** The attempt checkout opened for an order, if any. */
    fun findByOrderId(orderId: Long): PaymentAttempt?

    /** The attempt of [provider] that holds the provider's payment [externalPaymentId], if any. */
    fun findByProviderPaymentId(provider: PaymentProvider, externalPaymentId: String): PaymentAttempt?

    /**
     * Claims the provider-side create before it is sent, recording the key and the
     * first send time once. [ProviderRequestClaim.granted] is true for exactly one
     * caller at a time: the attempt is open, has no payment flow, was never sent or
     * is [ProviderRequestState.RESENDABLE], and its first send is recent enough that
     * the provider still keeps the key. Only that caller sends, with the stored key.
     */
    fun claimProviderRequest(id: Long, requestKey: String): ProviderRequestClaim

    /** The claimed send ended with an answer that allows the same key again. */
    fun markProviderRequestResendable(id: Long)

    /** The answer must not be replayed: nothing is sent for this attempt again. */
    fun blockProviderRequest(id: Long)

    /**
     * Stores the provider's payment flow id on an open attempt that has none. This is
     * the fence for handing out a payment: only the caller that gets
     * [ProviderPaymentIdOutcome.RECORDED] or [ProviderPaymentIdOutcome.ALREADY_RECORDED]
     * for the same id may return that flow to the customer.
     */
    fun recordProviderPaymentId(id: Long, externalPaymentId: String): ProviderPaymentIdRecord

    /**
     * Marks an open attempt FAILED if it has no payment flow. True when this call
     * closed it. An attempt with a stored flow is never closed here: that flow may be
     * payable, so it is ended at the provider and decided by its final state.
     */
    fun closeWithoutProviderPayment(id: Long): Boolean

    /**
     * Records a gateway outcome against a non-terminal attempt and returns the
     * attempt as it now stands.
     *
     * [AppliedPaymentResult.applied] reports whether this call is the one that wrote
     * the outcome. A concurrent retry that loses the race gets `false` along with the
     * winner's attempt rather than an error, so both callers go on to act on the same
     * settled fact.
     */
    fun applyResult(
        id: Long,
        status: PaymentAttemptStatus,
        externalPaymentId: String?
    ): AppliedPaymentResult
}

data class AppliedPaymentResult(
    val attempt: PaymentAttempt,
    val applied: Boolean
)

data class ProviderRequestClaim(
    val attempt: PaymentAttempt,
    val granted: Boolean
)

data class ProviderPaymentIdRecord(
    val attempt: PaymentAttempt,
    val outcome: ProviderPaymentIdOutcome
)

enum class ProviderPaymentIdOutcome {
    /** This call stored the id. */
    RECORDED,

    /** The same id was already stored, by a concurrent request for the same attempt. */
    ALREADY_RECORDED,

    /** A different flow is stored. Nothing may be handed out for this one. */
    CONFLICT,

    /** The attempt is settled. Nothing may be handed out. */
    CLOSED
}
