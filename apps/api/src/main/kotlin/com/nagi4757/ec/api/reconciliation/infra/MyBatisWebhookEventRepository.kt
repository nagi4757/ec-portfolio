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

    override fun findDue(limit: Int): List<WebhookEvent> = mapper.selectDueWebhookEvents(limit).map { it.toDomain() }

    override fun claim(event: WebhookEvent, retryDelay: Duration): Boolean =
        mapper.updateWebhookEventClaim(event.id, event.attempts, retryDelay.seconds) == 1

    override fun finish(id: Long, status: WebhookEventStatus, code: String?) {
        require(status != WebhookEventStatus.PENDING) { "A finished event is not PENDING" }
        mapper.updateWebhookEventFinished(id, status.name, code)
    }

    override fun recordRetry(id: Long, code: String) {
        mapper.updateWebhookEventRetry(id, code)
    }

    private fun WebhookEventRecord.toDomain() = WebhookEvent(
        id = id,
        eventId = eventId,
        eventType = eventType,
        resourceId = resourceId,
        status = WebhookEventStatus.valueOf(status),
        attempts = attempts
    )
}
