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

    /** PENDING events with attempts left whose next attempt is due, oldest first. */
    fun findDue(limit: Int, maxAttempts: Int): List<WebhookEvent>

    /**
     * PENDING events whose last allowed attempt was claimed and whose claim has
     * expired: the worker that claimed it never finished.
     */
    fun findExhausted(limit: Int, maxAttempts: Int): List<WebhookEvent>

    /**
     * Claims [event] for one attempt, if it has attempts left: counts the attempt and
     * holds the event for [lease] before any work, so a worker that dies leaves the
     * event to be retried once the lease ends. True for exactly one caller among
     * concurrent workers; the claimed attempt is `event.attempts + 1`.
     */
    fun claim(event: WebhookEvent, lease: Duration, maxAttempts: Int): Boolean

    /**
     * Ends a PENDING event as [status] if [claimedAttempt] is still its latest claim;
     * false when a later claim superseded it. [code] is a short reason, never a message.
     */
    fun finish(id: Long, claimedAttempt: Int, status: WebhookEventStatus, code: String?): Boolean

    /**
     * Keeps a PENDING event for its next attempt, [delay] from now, if [claimedAttempt]
     * is still its latest claim, and records why this attempt did not finish.
     */
    fun recordRetry(id: Long, claimedAttempt: Int, code: String, delay: Duration): Boolean
}
