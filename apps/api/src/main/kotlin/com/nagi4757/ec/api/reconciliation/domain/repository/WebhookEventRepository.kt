package com.nagi4757.ec.api.reconciliation.domain.repository

import com.nagi4757.ec.api.reconciliation.domain.model.NewWebhookEvent
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEvent
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEventStatus
import java.time.Duration

interface WebhookEventRepository {
    /**
     * Stores a delivery. The unique event id is the de-duplication: storing an id that
     * is already there fails with a DuplicateKeyException and stores nothing.
     */
    fun insert(event: NewWebhookEvent)

    fun findByEventId(eventId: String): WebhookEvent?

    /** PENDING events whose next attempt is due, oldest first. */
    fun findDue(limit: Int): List<WebhookEvent>

    /**
     * Claims [event] for one attempt: counts the attempt and moves the next one
     * [retryDelay] ahead before any work, so a worker that dies leaves the event to be
     * retried later. True for exactly one caller among concurrent workers.
     */
    fun claim(event: WebhookEvent, retryDelay: Duration): Boolean

    /** Ends a PENDING event as [status]; [code] is a short reason, never a message. */
    fun finish(id: Long, status: WebhookEventStatus, code: String?)

    /** Keeps a PENDING event for its next attempt and records why this one did not finish. */
    fun recordRetry(id: Long, code: String)
}
