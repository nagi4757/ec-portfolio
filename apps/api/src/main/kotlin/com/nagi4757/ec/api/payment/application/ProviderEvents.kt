package com.nagi4757.ec.api.payment.application

/**
 * PAY.JP's own copy of an event (`GET /v2/events/{id}`). Only the event's identity
 * and the resource it names are read. The resource body is never kept: a payment
 * flow event carries the flow's client secret.
 */
data class ProviderEventSnapshot(
    val id: String,
    val type: String,
    val liveMode: Boolean,
    /** `data.object`, such as `payment_flow`. */
    val resourceObject: String?,
    /** `data.id`, such as a flow or refund id. */
    val resourceId: String?
)

sealed interface ProviderEventLookupResult {
    data class Found(val event: ProviderEventSnapshot) : ProviderEventLookupResult

    /** The provider answered 404: not an event of this account, or not an event at all. */
    data object NotFound : ProviderEventLookupResult

    /** No usable answer. Nothing is decided from it. */
    data object Unavailable : ProviderEventLookupResult
}

/**
 * The server's own limits on calls that reach the payment provider (ADR-004 B7).
 * Counters are shared by every API task, so a restart or a second task during a
 * Spot failover does not reset them.
 */
interface ProviderCallLimiter {
    /**
     * Counts one call against [limit] for [subject] and says whether it may go ahead.
     * False when the limit of the current window is used up, while the provider asked
     * us to wait ([pause]), and also when the counter cannot be read: an outage of the
     * counter never becomes unlimited calls.
     */
    fun tryAcquire(limit: ProviderCallLimit, subject: String): Boolean

    /**
     * The provider answered 429: refuse every limited call, on every API task, for
     * [duration]. Requests already past their send claim are not affected; the next
     * customer and job calls are refused before they change anything.
     */
    fun pause(duration: java.time.Duration)
}

enum class ProviderCallLimit {
    /** Checkout start, payment-status, resume, cancel and a refund retry, per customer. */
    CUSTOMER,

    /** An operator's refund reconcile, per order. */
    OPERATOR_ORDER,

    /** The scan of the flow list for a create whose answer was lost, per payment attempt. */
    FLOW_SCAN,

    /** Items handled by the automatic jobs (webhook events, reconciliation), all tasks together. */
    AUTOMATIC,

    /** Every lookup (GET) sent to the provider, all tasks together, counted in ten-second windows. */
    PROVIDER_LOOKUP
}
