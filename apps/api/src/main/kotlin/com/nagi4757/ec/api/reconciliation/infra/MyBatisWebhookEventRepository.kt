package com.nagi4757.ec.api.reconciliation.infra

import com.nagi4757.ec.api.reconciliation.domain.model.NewWebhookEvent
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEvent
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEventStatus
import com.nagi4757.ec.api.reconciliation.domain.repository.WebhookEventRepository
import com.nagi4757.ec.api.reconciliation.infra.mapper.ReconciliationMapper
import com.nagi4757.ec.api.reconciliation.infra.mapper.WebhookEventRecord
import org.springframework.stereotype.Repository
import java.time.Duration

@Repository
class MyBatisWebhookEventRepository(
    private val mapper: ReconciliationMapper
) : WebhookEventRepository {
    override fun insert(event: NewWebhookEvent) {
        val inserted = mapper.insertWebhookEvent(
            eventId = event.eventId,
            eventType = event.eventType,
            liveMode = event.liveMode,
            resourceId = event.resourceId,
            status = event.status.name,
            lastError = event.lastError
        )
        check(inserted == 1) { "Webhook event ${event.eventId} was not stored" }
    }

    override fun findByEventId(eventId: String): WebhookEvent? =
        mapper.selectWebhookEventByEventId(eventId)?.toDomain()

    override fun findDue(limit: Int, maxAttempts: Int): List<WebhookEvent> =
        mapper.selectDueWebhookEvents(limit, maxAttempts).map { it.toDomain() }

    override fun findExhausted(limit: Int, maxAttempts: Int): List<WebhookEvent> =
        mapper.selectExhaustedWebhookEvents(limit, maxAttempts).map { it.toDomain() }

    override fun claim(event: WebhookEvent, lease: Duration, maxAttempts: Int): Boolean =
        mapper.updateWebhookEventClaim(event.id, event.attempts, maxAttempts, lease.seconds) == 1

    override fun finish(id: Long, claimedAttempt: Int, status: WebhookEventStatus, code: String?): Boolean {
        require(status != WebhookEventStatus.PENDING) { "A finished event is not PENDING" }
        return mapper.updateWebhookEventFinished(id, claimedAttempt, status.name, code) == 1
    }

    override fun recordRetry(id: Long, claimedAttempt: Int, code: String, delay: Duration): Boolean =
        mapper.updateWebhookEventRetry(id, claimedAttempt, code, delay.seconds) == 1

    private fun WebhookEventRecord.toDomain() = WebhookEvent(
        id = id,
        eventId = eventId,
        eventType = eventType,
        resourceId = resourceId,
        status = WebhookEventStatus.valueOf(status),
        attempts = attempts
    )
}
