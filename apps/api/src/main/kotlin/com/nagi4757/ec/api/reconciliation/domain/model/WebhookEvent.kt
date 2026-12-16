package com.nagi4757.ec.api.reconciliation.domain.model

/**
 * One PAY.JP event delivery in the inbox. Only what identifies the event and its
 * processing; never the payload, whose data carries a flow's client secret.
 */
data class WebhookEvent(
    val id: Long,
    val eventId: String,
    val eventType: String,
    /** The data.id the delivery named: a hint for skipping settled work, never acted on as such. */
    val resourceId: String?,
    val status: WebhookEventStatus,
    val attempts: Int
)

/** An event as it arrives, before it is stored. */
data class NewWebhookEvent(
    val eventId: String,
    val eventType: String,
    val liveMode: Boolean,
    val resourceId: String?,
    val status: WebhookEventStatus,
    val lastError: String?
)

enum class WebhookEventStatus {
    /** To be processed. */
    PENDING,

    /** Processed. */
    DONE,

    /** Nothing to do: another mode, a type that changes nothing, or not ours. */
    IGNORED,

    /** The attempts ran out; left for an operator. */
    FAILED
}

/** An attempt the automatic reconciliation may check, with the checks it already had. */
data class ReconcileItem(val id: Long, val orderId: Long, val checks: Int)
