package com.nagi4757.ec.api.payment.infra.payjp

import com.fasterxml.jackson.annotation.JsonProperty
import com.fasterxml.jackson.databind.DeserializationFeature
import com.fasterxml.jackson.module.kotlin.jacksonObjectMapper
import com.fasterxml.jackson.module.kotlin.readValue
import com.nagi4757.ec.api.payment.application.ClientSecret
import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.PaymentFlowSnapshot
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.PaymentFlowVerification
import org.slf4j.LoggerFactory
import org.springframework.http.MediaType
import org.springframework.web.client.RestClient
import org.springframework.web.client.RestClientException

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
 */
class PayjpPaymentFlowProvider(
    private val restClient: RestClient,
    override val liveMode: Boolean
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

    private fun classifyCreateFailure(answer: Answer.Failed): PaymentFlowCreateResult = when {
        answer.status == 409 && answer.code == "idempotency_timeout" ->
            PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        answer.status == 409 -> PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        answer.status in RESENDABLE_STATUSES -> PaymentFlowCreateResult.Unknown(sameKeyResendable = true)
        answer.status >= 500 -> PaymentFlowCreateResult.Unknown(sameKeyResendable = false)
        else -> PaymentFlowCreateResult.Rejected(answer.code)
    }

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
                    Answer.Failed(status, code)
                }
            } ?: Answer.NoResponse
        } catch (error: RestClientException) {
            // Connection refused, timeout, broken stream. The message may quote the
            // request, so only the type is logged.
            log.warn("PAY.JP {} got no answer ({})", label, error.javaClass.simpleName)
            Answer.NoResponse
        }

    private fun errorCode(body: ByteArray): String? =
        runCatching { json.readValue<PayjpErrorBody>(body).code }.getOrNull()

    private fun parseFlow(body: ByteArray): PaymentFlowSnapshot? {
        val parsed = runCatching { json.readValue<PayjpFlowBody>(body) }.getOrElse { error ->
            log.error("PAY.JP payment flow could not be read ({})", error.javaClass.simpleName)
            return null
        }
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

    private class PayjpErrorBody(val code: String? = null)

    private companion object {
        const val IDEMPOTENCY_KEY = "Idempotency-Key"
        const val METADATA_ORDER_ID = "order_id"
        const val METADATA_ATTEMPT_ID = "attempt_id"
        const val METADATA_REQUEST_KEY = "request_key"
        val RESENDABLE_STATUSES = setOf(429, 502, 503, 504)
        val PAYMENT_METHOD_TYPES = listOf("card")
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
