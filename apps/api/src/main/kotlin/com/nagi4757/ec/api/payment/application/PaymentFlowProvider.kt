package com.nagi4757.ec.api.payment.application

/**
 * A provider whose payments are made in the customer's browser against a payment flow
 * the server created (ADR-004). Money moves when the browser confirms the flow, so
 * the server never charges; it creates the flow, hands it out once, and decides the
 * outcome from its own lookup.
 *
 * Nothing returned here is trusted until it has been checked against the attempt
 * with [PaymentFlowVerification].
 */
interface PaymentFlowProvider {
    /** Whether this provider talks to live mode. A flow from the other mode is refused. */
    val liveMode: Boolean

    /**
     * Creates a flow. The caller must have recorded [CreatePaymentFlowRequest.idempotencyKey]
     * on the attempt before calling, so an unknown outcome can be resolved with it.
     */
    fun create(request: CreatePaymentFlowRequest): PaymentFlowCreateResult

    /** The provider's current view of a flow. */
    fun get(paymentFlowId: String): PaymentFlowLookupResult

    /**
     * Asks the provider to cancel a flow. The answer is informational only: a confirm
     * may be racing the cancel, so the caller decides from a lookup made afterwards.
     */
    fun cancel(paymentFlowId: String, idempotencyKey: String): PaymentFlowCancelResult

    /**
     * One page of flows, newest first (at most 100). The provider offers no filter on
     * metadata or time, so a flow whose create answer was lost is found by paging
     * and matching the create key the flow carries in its metadata.
     */
    fun listFlows(startingAfter: String?): PaymentFlowPageResult

    /**
     * Refunds a flow. The caller must have recorded
     * [CreateProviderRefundRequest.idempotencyKey] on the refund attempt before calling.
     */
    fun createRefund(request: CreateProviderRefundRequest): ProviderRefundCreateResult

    /** The provider's current view of a refund. */
    fun getRefund(refundId: String): ProviderRefundLookupResult

    /** The refunds of one flow (one page of at most 100). */
    fun listRefunds(paymentFlowId: String): ProviderRefundListResult

    /**
     * The provider's copy of an event, so a webhook delivery is acted on through
     * what PAY.JP says, never through the body that was posted to us.
     */
    fun getEvent(eventId: String): ProviderEventLookupResult
}

sealed interface PaymentFlowPageResult {
    data class Found(val flows: List<PaymentFlowSnapshot>, val hasMore: Boolean) : PaymentFlowPageResult

    data object Unavailable : PaymentFlowPageResult
}

data class CreatePaymentFlowRequest(
    val amountJpy: Long,
    val idempotencyKey: String,
    val orderId: Long,
    val paymentAttemptId: Long
) {
    init {
        require(amountJpy > 0) { "Payment amount must be positive" }
        require(idempotencyKey.isNotBlank()) { "Idempotency key must not be blank" }
    }
}

sealed interface PaymentFlowCreateResult {
    data class Created(val flow: PaymentFlowSnapshot) : PaymentFlowCreateResult

    /**
     * The provider did not say whether a flow was created. [sameKeyResendable] is true
     * when re-sending the same key is the documented way to find out (timeouts, 502 to
     * 504, rate limits, a request still running); false when it is not (a 500, whose
     * stored answer would only be replayed, or a key conflict).
     */
    data class Unknown(val sameKeyResendable: Boolean) : PaymentFlowCreateResult

    /** The provider refused the request: no flow exists for this key. */
    data class Rejected(val code: String?) : PaymentFlowCreateResult
}

sealed interface PaymentFlowLookupResult {
    data class Found(val flow: PaymentFlowSnapshot) : PaymentFlowLookupResult

    /** No usable answer. The caller keeps the stock and changes nothing. */
    data object Unavailable : PaymentFlowLookupResult
}

enum class PaymentFlowCancelResult {
    ACCEPTED,
    REFUSED,
    UNKNOWN
}

/**
 * The fields of a flow that the server checks and acts on. The client secret is kept
 * apart in [ClientSecret] so it cannot leak through a log line or a toString.
 */
data class PaymentFlowSnapshot(
    val id: String,
    val liveMode: Boolean,
    val amount: Long,
    val amountReceived: Long?,
    val currency: String,
    val captureMethod: String,
    val status: PaymentFlowStatus,
    val metadataOrderId: String?,
    val metadataPaymentAttemptId: String?,
    /** The create key, echoed in metadata: ties the flow to one attempt in one database. */
    val metadataRequestKey: String?,
    val clientSecret: ClientSecret?
)

enum class PaymentFlowStatus {
    REQUIRES_PAYMENT_METHOD,
    REQUIRES_CONFIRMATION,
    REQUIRES_ACTION,
    PROCESSING,
    REQUIRES_CAPTURE,
    SUCCEEDED,
    CANCELED,

    /** A status this code does not know. Treated like an unanswered lookup. */
    UNKNOWN;

    /** The customer can still pay this flow in the browser. */
    fun isPayableInBrowser(): Boolean =
        this == REQUIRES_PAYMENT_METHOD || this == REQUIRES_CONFIRMATION || this == REQUIRES_ACTION
}

/**
 * The value the browser needs to pay a flow. The provider forbids storing or logging
 * it, so it is never persisted, and [toString] never shows it.
 */
class ClientSecret(val value: String) {
    init {
        require(value.isNotBlank()) { "Client secret must not be blank" }
    }

    override fun toString(): String = "ClientSecret(redacted)"
}
