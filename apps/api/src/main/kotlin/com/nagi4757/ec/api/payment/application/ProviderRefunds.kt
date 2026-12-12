package com.nagi4757.ec.api.payment.application

/**
 * A full refund of a payment flow (ADR-004 B4). The amount is always the whole
 * charge; it is sent explicitly so the refund object can be checked against it.
 */
data class CreateProviderRefundRequest(
    val paymentFlowId: String,
    val amountJpy: Long,
    val idempotencyKey: String,
    val orderId: Long,
    val paymentAttemptId: Long,
    val refundAttemptId: Long
) {
    init {
        require(paymentFlowId.isNotBlank()) { "Payment flow id must not be blank" }
        require(amountJpy > 0) { "Refund amount must be positive" }
        require(idempotencyKey.isNotBlank()) { "Idempotency key must not be blank" }
    }
}

sealed interface ProviderRefundCreateResult {
    data class Created(val refund: ProviderRefundSnapshot) : ProviderRefundCreateResult

    /** As [PaymentFlowCreateResult.Unknown]: the provider did not say whether a refund exists. */
    data class Unknown(val sameKeyResendable: Boolean) : ProviderRefundCreateResult

    /**
     * The provider refused this request; no refund exists for this key.
     * `already_refunded` and `refund_exceeds_payment` are refusals too, but they say
     * something else refunded the flow, so they are never read as success or failure.
     *
     * [credentialsRefused] marks a refusal of the credentials (401, 403): the request
     * never reached the key, and every request is refused alike until the
     * credentials change.
     */
    data class Rejected(val code: String?, val credentialsRefused: Boolean = false) : ProviderRefundCreateResult
}

sealed interface ProviderRefundLookupResult {
    data class Found(val refund: ProviderRefundSnapshot) : ProviderRefundLookupResult

    data object Unavailable : ProviderRefundLookupResult
}

sealed interface ProviderRefundListResult {
    data class Found(val refunds: List<ProviderRefundSnapshot>, val hasMore: Boolean) : ProviderRefundListResult

    data object Unavailable : ProviderRefundListResult
}

/**
 * The fields of a refund the server checks and acts on. A refund object carries no
 * currency; the currency is checked on the flow before the refund is requested.
 */
data class ProviderRefundSnapshot(
    val id: String,
    val liveMode: Boolean,
    val paymentFlowId: String,
    val amount: Long,
    val status: ProviderRefundStatus,
    val metadataOrderId: String?,
    val metadataPaymentAttemptId: String?,
    val metadataRefundAttemptId: String?,
    val metadataRequestKey: String?
)

enum class ProviderRefundStatus {
    SUCCEEDED,
    PENDING,
    REQUIRES_ACTION,
    FAILED,
    CANCELED,

    /** A status this code does not know. Never read as an outcome. */
    UNKNOWN
}
