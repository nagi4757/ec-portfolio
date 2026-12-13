package com.nagi4757.ec.api.payment.infra.payjp

import com.fasterxml.jackson.annotation.JsonProperty
import com.fasterxml.jackson.databind.DeserializationFeature
import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.module.kotlin.jacksonObjectMapper
import com.fasterxml.jackson.module.kotlin.readValue
import com.nagi4757.ec.api.payment.application.ClientSecret
import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.CreateProviderRefundRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowPageResult
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.PaymentFlowSnapshot
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.PaymentFlowVerification
import com.nagi4757.ec.api.payment.application.ProviderEventLookupResult
import com.nagi4757.ec.api.payment.application.ProviderEventSnapshot
import com.nagi4757.ec.api.payment.application.ProviderRefundCreateResult
import com.nagi4757.ec.api.payment.application.ProviderRefundListResult
import com.nagi4757.ec.api.payment.application.ProviderRefundLookupResult
import com.nagi4757.ec.api.payment.application.ProviderRefundSnapshot
import com.nagi4757.ec.api.payment.application.ProviderRefundStatus
import org.slf4j.LoggerFactory
import org.springframework.http.MediaType
import org.springframework.web.client.RestClient
import org.springframework.web.client.RestClientException
import java.time.Duration
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

/**
 * PAY.JP API v2 payment flows over HTTP. PAY.JP has no Java or Kotlin SDK.
 *
 * What this class never does: log a request or response body (a flow carries its
 * client secret), retry on its own, or treat an unanswered call as an answer. Each
 * call is made once; the caller decides what happens next from the classified result.
 *
 * Classification of a create follows the provider's documentation and what test mode
 * showed (ADR-004):
 * - 2xx: created; a replay of the same key returns the same flow.
 * - 409 `idempotency_timeout`, 429, 502, 503, 504, no response: unknown, and the
 *   same key may be re-sent to find out.
 * - 409 `idempotency_conflict`, 500 and other 5xx: unknown, and the same key would
 *   only replay that answer.
 * - Any other 4xx: refused; no flow exists for the key.
 *
 * A refund is classified the same way. Lists are read one page at a time and never
 * logged: a flow list carries every flow's client secret. So does an event of a flow,
 * of which only the identity and the resource id are read.
 */
class PayjpPaymentFlowProvider(
    private val restClient: RestClient,
    override val liveMode: Boolean,
    /** Told how long PAY.JP asked us to wait after a 429 (`Retry-After`). */
    private val onRateLimited: (Duration) -> Unit = {}
) : PaymentFlowProvider {
    private val log = LoggerFactory.getLogger(javaClass)
    private val json = jacksonObjectMapper().configure(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, false)

    override fun create(request: CreatePaymentFlowRequest): PaymentFlowCreateResult {
        val body = mapOf(
            "amount" to request.amountJpy,
            "currency" to PaymentFlowVerification.CURRENCY,
            "capture_method" to PaymentFlowVerification.CAPTURE_METHOD,
            // Cards only (ADR-004). Without this list PAY.JP offers every method the
            // account enables, PayPay and Apple Pay included.
            "payment_method_types" to PAYMENT_METHOD_TYPES,
            // The return URL must not carry the client secret (ADR-004 B6).
            "redirect_options" to mapOf("include_client_secret" to false),
            "metadata" to mapOf(
                METADATA_ORDER_ID to request.orderId.toString(),
                METADATA_ATTEMPT_ID to request.paymentAttemptId.toString(),
                METADATA_REQUEST_KEY to request.idempotencyKey
            )
        )
        val answer = send("POST /v2/payment_flows") {
            restClient.post()
                .uri("/v2/payment_flows")
                .header(IDEMPOTENCY_KEY, request.idempotencyKey)
                .contentType(MediaType.APPLICATION_JSON)
                .body(json.writeValueAsString(body))
        }
        return when (answer) {
            is Answer.Ok -> parseFlow(answer.body)?.let { PaymentFlowCreateResult.Created(it) }
                // A 2xx we cannot read still means the flow may exist; the same key
                // replays this answer, so it is safe to ask again.
                ?: PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
            is Answer.Failed -> classifyCreateFailure(answer)
            Answer.NoResponse -> PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        }
    }

    override fun get(paymentFlowId: String): PaymentFlowLookupResult {
        val answer = send("GET /v2/payment_flows/{id}") {
            restClient.get().uri("/v2/payment_flows/{id}", paymentFlowId)
        }
        val flow = (answer as? Answer.Ok)?.let { parseFlow(it.body) }
        return flow?.let { PaymentFlowLookupResult.Found(it) } ?: PaymentFlowLookupResult.Unavailable
    }

    override fun cancel(paymentFlowId: String, idempotencyKey: String): PaymentFlowCancelResult {
        val answer = send("POST /v2/payment_flows/{id}/cancel") {
            restClient.post()
                .uri("/v2/payment_flows/{id}/cancel", paymentFlowId)
                .header(IDEMPOTENCY_KEY, idempotencyKey)
                .contentType(MediaType.APPLICATION_JSON)
                .body("{}")
        }
        return when {
            answer is Answer.Ok -> PaymentFlowCancelResult.ACCEPTED
            answer is Answer.Failed && answer.status in 400..499 && answer.status != 409 && answer.status != 429 ->
                PaymentFlowCancelResult.REFUSED
            else -> PaymentFlowCancelResult.UNKNOWN
        }
    }

    override fun listFlows(startingAfter: String?): PaymentFlowPageResult {
        val answer = send("GET /v2/payment_flows") {
            restClient.get().uri { builder ->
                builder.path("/v2/payment_flows").queryParam("limit", PAGE_LIMIT)
                    .apply { startingAfter?.let { queryParam("starting_after", it) } }
                    .build()
            }
        }
        val page = (answer as? Answer.Ok)?.let { parseList(it.body) } ?: return PaymentFlowPageResult.Unavailable
        val flows = requireNotNull(page.data).map { parseFlow(it) ?: return PaymentFlowPageResult.Unavailable }
        return PaymentFlowPageResult.Found(flows, page.hasMore == true)
    }

    override fun createRefund(request: CreateProviderRefundRequest): ProviderRefundCreateResult {
        val body = mapOf(
            "payment_flow_id" to request.paymentFlowId,
            "amount" to request.amountJpy,
            "metadata" to mapOf(
                METADATA_ORDER_ID to request.orderId.toString(),
                METADATA_PAYMENT_ATTEMPT_ID to request.paymentAttemptId.toString(),
                METADATA_REFUND_ATTEMPT_ID to request.refundAttemptId.toString(),
                METADATA_REQUEST_KEY to request.idempotencyKey
            )
        )
        val answer = send("POST /v2/payment_refunds") {
            restClient.post()
                .uri("/v2/payment_refunds")
                .header(IDEMPOTENCY_KEY, request.idempotencyKey)
                .contentType(MediaType.APPLICATION_JSON)
                .body(json.writeValueAsString(body))
        }
        return when (answer) {
            is Answer.Ok -> parseRefund(answer.body)?.let { ProviderRefundCreateResult.Created(it) }
                ?: ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
            is Answer.Failed -> when (val failure = classifyFailure(answer)) {
                Failure.Resendable -> ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
                Failure.NotResendable -> ProviderRefundCreateResult.Unknown(sameKeyResendable = false)
                Failure.Refused -> ProviderRefundCreateResult.Rejected(
                    answer.code,
                    credentialsRefused = answer.status in CREDENTIAL_STATUSES
                )
            }
            Answer.NoResponse -> ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
        }
    }

    override fun getRefund(refundId: String): ProviderRefundLookupResult {
        val answer = send("GET /v2/payment_refunds/{id}") {
            restClient.get().uri("/v2/payment_refunds/{id}", refundId)
        }
        val refund = (answer as? Answer.Ok)?.let { parseRefund(it.body) }
        return refund?.let { ProviderRefundLookupResult.Found(it) } ?: ProviderRefundLookupResult.Unavailable
    }

    override fun listRefunds(paymentFlowId: String): ProviderRefundListResult {
        val answer = send("GET /v2/payment_flows/{id}/refunds") {
            restClient.get().uri("/v2/payment_flows/{id}/refunds?limit={limit}", paymentFlowId, PAGE_LIMIT)
        }
        val page = (answer as? Answer.Ok)?.let { parseList(it.body) } ?: return ProviderRefundListResult.Unavailable
        val refunds = requireNotNull(page.data).map { parseRefund(it) ?: return ProviderRefundListResult.Unavailable }
        return ProviderRefundListResult.Found(refunds, page.hasMore == true)
    }

    override fun getEvent(eventId: String): ProviderEventLookupResult {
        val answer = send("GET /v2/events/{id}") {
            restClient.get().uri("/v2/events/{id}", eventId)
        }
        return when {
            answer is Answer.Ok -> parseEvent(answer.body)?.let { ProviderEventLookupResult.Found(it) }
                ?: ProviderEventLookupResult.Unavailable
            answer is Answer.Failed && answer.status == 404 -> ProviderEventLookupResult.NotFound
            else -> ProviderEventLookupResult.Unavailable
        }
    }

    private fun classifyCreateFailure(answer: Answer.Failed): PaymentFlowCreateResult = when (classifyFailure(answer)) {
        Failure.Resendable -> PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        Failure.NotResendable -> PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        Failure.Refused -> PaymentFlowCreateResult.Rejected(answer.code)
    }

    private fun classifyFailure(answer: Answer.Failed): Failure = when {
        answer.status == 409 && answer.code == "idempotency_timeout" -> Failure.Resendable
        answer.status == 409 -> Failure.NotResendable
        answer.status in RESENDABLE_STATUSES -> Failure.Resendable
        answer.status >= 500 -> Failure.NotResendable
        else -> Failure.Refused
    }

    private enum class Failure { Resendable, NotResendable, Refused }

    private fun send(label: String, request: () -> RestClient.RequestHeadersSpec<*>): Answer =
        try {
            request().exchange { _, response ->
                val status = response.statusCode.value()
                val body = response.body.readAllBytes()
                if (status in 200..299) {
                    Answer.Ok(body)
                } else {
                    val code = errorCode(body)
                    log.warn("PAY.JP {} answered {} ({})", label, status, code)
                    if (status == TOO_MANY_REQUESTS) onRateLimited(retryAfter(response.headers.getFirst(RETRY_AFTER)))
                    Answer.Failed(status, code)
                }
            } ?: Answer.NoResponse
        } catch (error: RestClientException) {
            // Connection refused, timeout, broken stream. The message may quote the
            // request, so only the type is logged.
            log.warn("PAY.JP {} got no answer ({})", label, error.javaClass.simpleName)
            Answer.NoResponse
        }

    /**
     * The guide asks to wait for `Retry-After` and does not say whether it is seconds
     * or a date, so both are read. Without a readable value, a minute.
     */
    private fun retryAfter(value: String?): Duration {
        val text = value?.trim().orEmpty()
        text.toLongOrNull()?.let { return Duration.ofSeconds(it.coerceAtLeast(0)) }
        return runCatching {
            Duration.between(java.time.Instant.now(), ZonedDateTime.parse(text, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant())
        }.getOrNull()?.takeUnless { it.isNegative } ?: DEFAULT_RETRY_AFTER
    }

    private fun errorCode(body: ByteArray): String? =
        runCatching { json.readValue<PayjpErrorBody>(body).code }.getOrNull()

    private fun parseFlow(body: ByteArray): PaymentFlowSnapshot? =
        runCatching { json.readValue<PayjpFlowBody>(body) }
            .onFailure { log.error("PAY.JP payment flow could not be read ({})", it.javaClass.simpleName) }
            .getOrNull()
            ?.let(::parseFlow)

    private fun parseFlow(node: JsonNode): PaymentFlowSnapshot? =
        runCatching { json.treeToValue(node, PayjpFlowBody::class.java) }.getOrNull()?.let(::parseFlow)

    private fun parseFlow(parsed: PayjpFlowBody): PaymentFlowSnapshot? {
        val id = parsed.id ?: return null
        return PaymentFlowSnapshot(
            id = id,
            liveMode = parsed.livemode ?: return null,
            amount = parsed.amount ?: return null,
            amountReceived = parsed.amountReceived,
            currency = parsed.currency ?: return null,
            captureMethod = parsed.captureMethod ?: return null,
            status = STATUSES[parsed.status] ?: PaymentFlowStatus.UNKNOWN,
            metadataOrderId = parsed.metadata?.get(METADATA_ORDER_ID),
            metadataPaymentAttemptId = parsed.metadata?.get(METADATA_ATTEMPT_ID),
            metadataRequestKey = parsed.metadata?.get(METADATA_REQUEST_KEY),
            clientSecret = parsed.clientSecret?.takeIf { it.isNotBlank() }?.let(::ClientSecret)
        )
    }

    private fun parseRefund(body: ByteArray): ProviderRefundSnapshot? =
        runCatching { json.readValue<PayjpRefundBody>(body) }
            .onFailure { log.error("PAY.JP refund could not be read ({})", it.javaClass.simpleName) }
            .getOrNull()
            ?.let(::parseRefund)

    private fun parseRefund(node: JsonNode): ProviderRefundSnapshot? =
        runCatching { json.treeToValue(node, PayjpRefundBody::class.java) }.getOrNull()?.let(::parseRefund)

    private fun parseRefund(parsed: PayjpRefundBody): ProviderRefundSnapshot? {
        return ProviderRefundSnapshot(
            id = parsed.id ?: return null,
            liveMode = parsed.livemode ?: return null,
            paymentFlowId = parsed.paymentFlowId ?: return null,
            amount = parsed.amount ?: return null,
            status = REFUND_STATUSES[parsed.status] ?: ProviderRefundStatus.UNKNOWN,
            metadataOrderId = parsed.metadata?.get(METADATA_ORDER_ID),
            metadataPaymentAttemptId = parsed.metadata?.get(METADATA_PAYMENT_ATTEMPT_ID),
            metadataRefundAttemptId = parsed.metadata?.get(METADATA_REFUND_ATTEMPT_ID),
            metadataRequestKey = parsed.metadata?.get(METADATA_REQUEST_KEY)
        )
    }

    /** Only the event's identity and `data.object` / `data.id`; the rest of `data` is skipped. */
    private fun parseEvent(body: ByteArray): ProviderEventSnapshot? {
        val parsed = runCatching { json.readValue<PayjpEventBody>(body) }
            .onFailure { log.error("PAY.JP event could not be read ({})", it.javaClass.simpleName) }
            .getOrNull()
            ?: return null
        return ProviderEventSnapshot(
            id = parsed.id ?: return null,
            type = parsed.type ?: return null,
            liveMode = parsed.livemode ?: return null,
            resourceObject = parsed.data?.objectType,
            resourceId = parsed.data?.id
        )
    }

    /** A list envelope; an unreadable one is no answer. */
    private fun parseList(body: ByteArray): PayjpListBody? =
        runCatching { json.readValue<PayjpListBody>(body) }
            .onFailure { log.error("PAY.JP list could not be read ({})", it.javaClass.simpleName) }
            .getOrNull()
            // A list without `has_more` or `data` is not an empty, complete list: a
            // caller would otherwise read "nothing there" and act on it.
            ?.takeIf { it.hasMore != null && it.data != null }

    private sealed interface Answer {
        class Ok(val body: ByteArray) : Answer
        class Failed(val status: Int, val code: String?) : Answer
        data object NoResponse : Answer
    }

    private class PayjpFlowBody(
        val id: String? = null,
        val livemode: Boolean? = null,
        val amount: Long? = null,
        @JsonProperty("amount_received") val amountReceived: Long? = null,
        val currency: String? = null,
        @JsonProperty("capture_method") val captureMethod: String? = null,
        val status: String? = null,
        val metadata: Map<String, String>? = null,
        @JsonProperty("client_secret") val clientSecret: String? = null
    ) {
        override fun toString(): String = "PayjpFlowBody(id=$id, status=$status)"
    }

    private class PayjpRefundBody(
        val id: String? = null,
        val livemode: Boolean? = null,
        @JsonProperty("payment_flow_id") val paymentFlowId: String? = null,
        val amount: Long? = null,
        val status: String? = null,
        val metadata: Map<String, String>? = null
    )

    private class PayjpListBody(
        @JsonProperty("has_more") val hasMore: Boolean? = null,
        val data: List<JsonNode>? = null
    ) {
        override fun toString(): String = "PayjpListBody(size=${data?.size}, hasMore=$hasMore)"
    }

    private class PayjpEventBody(
        val id: String? = null,
        val type: String? = null,
        val livemode: Boolean? = null,
        val data: PayjpEventData? = null
    ) {
        override fun toString(): String = "PayjpEventBody(id=$id, type=$type)"
    }

    /** The two fields read from an event's resource; everything else in it is skipped. */
    private class PayjpEventData(
        val id: String? = null,
        @JsonProperty("object") val objectType: String? = null
    )

    private class PayjpErrorBody(val code: String? = null)

    private companion object {
        const val IDEMPOTENCY_KEY = "Idempotency-Key"
        const val METADATA_ORDER_ID = "order_id"
        const val METADATA_ATTEMPT_ID = "attempt_id"
        const val METADATA_REQUEST_KEY = "request_key"
        const val METADATA_PAYMENT_ATTEMPT_ID = "payment_attempt_id"
        const val METADATA_REFUND_ATTEMPT_ID = "refund_attempt_id"
        const val PAGE_LIMIT = 100
        val RESENDABLE_STATUSES = setOf(429, 502, 503, 504)
        const val TOO_MANY_REQUESTS = 429
        const val RETRY_AFTER = "Retry-After"
        val DEFAULT_RETRY_AFTER: Duration = Duration.ofMinutes(1)
        val CREDENTIAL_STATUSES = setOf(401, 403)
        val PAYMENT_METHOD_TYPES = listOf("card")
        val REFUND_STATUSES = mapOf(
            "succeeded" to ProviderRefundStatus.SUCCEEDED,
            "pending" to ProviderRefundStatus.PENDING,
            "requires_action" to ProviderRefundStatus.REQUIRES_ACTION,
            "failed" to ProviderRefundStatus.FAILED,
            "canceled" to ProviderRefundStatus.CANCELED
        )
        val STATUSES = mapOf(
            "requires_payment_method" to PaymentFlowStatus.REQUIRES_PAYMENT_METHOD,
            "requires_confirmation" to PaymentFlowStatus.REQUIRES_CONFIRMATION,
            "requires_action" to PaymentFlowStatus.REQUIRES_ACTION,
            "processing" to PaymentFlowStatus.PROCESSING,
            "requires_capture" to PaymentFlowStatus.REQUIRES_CAPTURE,
            "succeeded" to PaymentFlowStatus.SUCCEEDED,
            "canceled" to PaymentFlowStatus.CANCELED
        )
    }
}
