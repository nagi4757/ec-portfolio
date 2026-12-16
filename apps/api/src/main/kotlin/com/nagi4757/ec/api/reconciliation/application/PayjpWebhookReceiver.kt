package com.nagi4757.ec.api.reconciliation.application

import com.fasterxml.jackson.databind.DeserializationFeature
import com.fasterxml.jackson.module.kotlin.jacksonObjectMapper
import com.fasterxml.jackson.module.kotlin.readValue
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ApplicationException
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.infra.payjp.PayjpProperties
import com.nagi4757.ec.api.reconciliation.domain.model.NewWebhookEvent
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEventStatus
import com.nagi4757.ec.api.reconciliation.domain.repository.WebhookEventRepository
import org.slf4j.LoggerFactory
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.dao.DuplicateKeyException
import org.springframework.stereotype.Service
import org.springframework.transaction.support.TransactionTemplate
import java.security.MessageDigest

/**
 * Receives a PAY.JP webhook into the durable inbox (ADR-004 B5). Receiving and
 * processing are apart: this only authenticates the delivery, reads the event's
 * identity and commits it; [PayjpEventProcessor] acts on it later, through PAY.JP's
 * own copy of the event.
 *
 * - The token is compared in constant time, before the body is read. With no token
 *   configured every delivery is refused.
 * - Only `id`, `type`, `livemode` and `data.id` are read from the body. Nothing of it
 *   is logged or stored beyond them: its `data` is the resource, and a payment flow
 *   event carries the flow's client secret.
 * - The event is committed before the caller answers 2xx. A failed commit fails the
 *   request, and PAY.JP sends the event again. An event id already stored is answered
 *   2xx and stored once.
 */
@Service
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
class PayjpWebhookReceiver(
    properties: PayjpProperties,
    private val provider: PaymentFlowProvider,
    private val repository: WebhookEventRepository,
    private val transactionTemplate: TransactionTemplate
) {
    private val log = LoggerFactory.getLogger(javaClass)
    private val json = jacksonObjectMapper().configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false)

    /** Null when no token is configured: then nothing is accepted. */
    private val expectedTokenDigest: ByteArray? = properties.webhookToken.takeIf { it.isNotBlank() }?.let(::sha256)

    init {
        if (expectedTokenDigest == null) {
            log.info("No PAY.JP webhook token is configured; webhooks are refused and reconciliation alone recovers payments")
        }
    }

    /** Refuses a delivery without the configured token. The token itself is never logged. */
    fun authenticate(token: String?) {
        val expected = expectedTokenDigest
        // Both sides are hashed first, so neither the content nor the length of the
        // configured token shows in the comparison time.
        if (expected == null || token == null || !MessageDigest.isEqual(sha256(token), expected)) {
            log.warn("PAY.JP webhook refused: the token is missing or does not match")
            throw ApplicationException(ApiErrorCode.UNAUTHORIZED)
        }
    }

    /** Stores the delivery and returns how it was recorded; call [authenticate] first. */
    fun receive(body: ByteArray): WebhookReceipt {
        val event = parse(body)
        return try {
            transactionTemplate.executeWithoutResult { repository.insert(event) }
            log.info("PAY.JP event {} ({}) recorded as {}", event.eventId, event.eventType, event.status)
            if (event.status == WebhookEventStatus.PENDING) WebhookReceipt.RECORDED else WebhookReceipt.IGNORED
        } catch (duplicate: DuplicateKeyException) {
            // A redelivery, for instance after our answer was lost. Stored once.
            log.info("PAY.JP event {} was already recorded", event.eventId)
            WebhookReceipt.DUPLICATE
        }
    }

    private fun parse(body: ByteArray): NewWebhookEvent {
        val envelope = runCatching { json.readValue<WebhookEnvelope>(body) }.getOrNull()
        val eventId = envelope?.id?.takeIf { ID_PATTERN.matches(it) }
        val eventType = envelope?.type?.takeIf { TYPE_PATTERN.matches(it) }
        val liveMode = envelope?.livemode
        val resourceId = envelope?.data?.id
        if (eventId == null || eventType == null || liveMode == null || (resourceId != null && !ID_PATTERN.matches(resourceId))) {
            log.warn("PAY.JP webhook refused: the body is not a readable event")
            throw ApplicationException(ApiErrorCode.MALFORMED_REQUEST)
        }
        val ignoredBecause = when {
            liveMode != provider.liveMode -> IGNORED_LIVE_MODE
            eventType !in HANDLED_TYPES -> IGNORED_TYPE
            else -> null
        }
        return NewWebhookEvent(
            eventId = eventId,
            eventType = eventType,
            liveMode = liveMode,
            resourceId = resourceId,
            status = if (ignoredBecause == null) WebhookEventStatus.PENDING else WebhookEventStatus.IGNORED,
            lastError = ignoredBecause
        )
    }

    /** The only fields read from a delivery. */
    private class WebhookEnvelope(
        val id: String? = null,
        val type: String? = null,
        val livemode: Boolean? = null,
        val data: WebhookData? = null
    ) {
        override fun toString(): String = "WebhookEnvelope(id=$id, type=$type)"
    }

    private class WebhookData(val id: String? = null)

    companion object {
        /** Events that can change a payment or a refund here; any other type changes nothing. */
        val PAYMENT_FLOW_TYPES = setOf("payment_flow.created", "payment_flow.succeeded", "payment_flow.canceled")
        val REFUND_TYPES = setOf("refund.created", "refund.updated", "refund.failed")
        private val HANDLED_TYPES = PAYMENT_FLOW_TYPES + REFUND_TYPES
        private val ID_PATTERN = Regex("^[A-Za-z0-9_]{1,64}$")
        private val TYPE_PATTERN = Regex("^[a-z0-9_.]{1,64}$")
        private const val IGNORED_LIVE_MODE = "livemode"
        private const val IGNORED_TYPE = "unhandled_type"

        private fun sha256(value: String): ByteArray =
            MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
    }
}

enum class WebhookReceipt { RECORDED, IGNORED, DUPLICATE }
