package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.CreateProviderRefundRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowPageResult
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
import com.nagi4757.ec.api.payment.application.ProviderEventLookupResult
import com.nagi4757.ec.api.payment.application.ProviderEventSnapshot
import com.nagi4757.ec.api.payment.application.ProviderRefundCreateResult
import com.nagi4757.ec.api.payment.application.ProviderRefundListResult
import com.nagi4757.ec.api.payment.application.ProviderRefundLookupResult
import com.nagi4757.ec.api.payment.application.ProviderRefundSnapshot
import com.nagi4757.ec.api.payment.application.ProviderRefundStatus
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.extension.ExtendWith
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.CsvSource
import org.springframework.boot.test.system.CapturedOutput
import org.springframework.boot.test.system.OutputCaptureExtension
import org.springframework.http.HttpMethod
import org.springframework.http.HttpStatus
import org.springframework.http.MediaType
import org.springframework.test.web.client.ExpectedCount.once
import org.springframework.test.web.client.MockRestServiceServer
import org.springframework.test.web.client.match.MockRestRequestMatchers.content
import org.springframework.test.web.client.match.MockRestRequestMatchers.header
import org.springframework.test.web.client.match.MockRestRequestMatchers.jsonPath
import org.springframework.test.web.client.match.MockRestRequestMatchers.method
import org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo
import org.springframework.test.web.client.response.MockRestResponseCreators.withStatus
import org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess
import org.springframework.web.client.RestClient
import java.net.SocketTimeoutException
import java.time.Duration
import java.time.ZoneOffset
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

/**
 * The HTTP contract of the PAY.JP client against recorded response shapes from test
 * mode (ADR-004). No network: every answer comes from MockRestServiceServer.
 */
@ExtendWith(OutputCaptureExtension::class)
class PayjpPaymentFlowProviderTest {
    private val builder = RestClient.builder().baseUrl(BASE_URL)
    private val server = MockRestServiceServer.bindTo(builder).build()
    private val provider = PayjpPaymentFlowProvider(builder.build(), liveMode = false)

    @Test
    fun `create sends the key, keeps the secret out of the return url and tags the flow`() {
        server.expect(once(), requestTo("$BASE_URL/v2/payment_flows"))
            .andExpect(method(HttpMethod.POST))
            .andExpect(header("Idempotency-Key", REQUEST_KEY))
            .andExpect(jsonPath("$.amount").value(1000))
            .andExpect(jsonPath("$.currency").value("jpy"))
            .andExpect(jsonPath("$.capture_method").value("automatic"))
            .andExpect(jsonPath("$.redirect_options.include_client_secret").value(false))
            .andExpect(jsonPath("$.metadata.order_id").value("11"))
            .andExpect(jsonPath("$.metadata.attempt_id").value("22"))
            .andExpect(jsonPath("$.metadata.request_key").value(REQUEST_KEY))
            .andExpect(jsonPath("$.confirm").doesNotExist())
            .andRespond(withSuccess(flowJson("requires_payment_method"), MediaType.APPLICATION_JSON))

        val result = provider.create(REQUEST)

        server.verify()
        val flow = (result as PaymentFlowCreateResult.Created).flow
        assertThat(flow.id).isEqualTo(FLOW_ID)
        assertThat(flow.status).isEqualTo(PaymentFlowStatus.REQUIRES_PAYMENT_METHOD)
        assertThat(flow.liveMode).isFalse()
        assertThat(flow.amount).isEqualTo(1000)
        assertThat(flow.amountReceived).isNull()
        assertThat(flow.metadataOrderId).isEqualTo("11")
        assertThat(flow.metadataPaymentAttemptId).isEqualTo("22")
        assertThat(flow.metadataRequestKey).isEqualTo(REQUEST_KEY)
        assertThat(flow.clientSecret?.value).isEqualTo(CLIENT_SECRET)
    }

    @Test
    fun `create offers the card alone, so the payment form shows neither PayPay nor Apple Pay`() {
        server.expect(once(), requestTo("$BASE_URL/v2/payment_flows"))
            .andExpect(jsonPath("$.payment_method_types.length()").value(1))
            .andExpect(jsonPath("$.payment_method_types[0]").value("card"))
            .andRespond(withSuccess(flowJson("requires_payment_method"), MediaType.APPLICATION_JSON))

        provider.create(REQUEST)

        server.verify()
    }

    @Test
    fun `the client secret never shows in a toString or in the logs`(output: CapturedOutput) {
        server.expect(requestTo("$BASE_URL/v2/payment_flows"))
            .andRespond(withSuccess(flowJson("requires_payment_method"), MediaType.APPLICATION_JSON))
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID"))
            .andRespond(withStatus(HttpStatus.INTERNAL_SERVER_ERROR).body(flowJson("succeeded")))

        val flow = (provider.create(REQUEST) as PaymentFlowCreateResult.Created).flow
        provider.get(FLOW_ID)

        assertThat(flow.toString()).doesNotContain(CLIENT_SECRET)
        assertThat(flow.clientSecret.toString()).isEqualTo("ClientSecret(redacted)")
        assertThat(output.all).doesNotContain(CLIENT_SECRET)
    }

    @ParameterizedTest(name = "{0} {1} -> resendable={2}")
    @CsvSource(
        "409, idempotency_timeout, true",
        "409, idempotency_conflict, false",
        "429, rate_limit, true",
        "500, internal_error, false",
        "502, bad_gateway, true",
        "503, unavailable, true",
        "504, timeout, true"
    )
    fun `create answers without a flow are unknown, and only some may be re-sent with the same key`(
        status: Int,
        code: String,
        resendable: Boolean
    ) {
        server.expect(requestTo("$BASE_URL/v2/payment_flows"))
            .andRespond(withStatus(HttpStatus.valueOf(status)).body(errorJson(status, code)).contentType(MediaType.APPLICATION_JSON))

        assertThat(provider.create(REQUEST)).isEqualTo(PaymentFlowCreateResult.Unknown(sameKeyResendable = resendable))
    }

    @ParameterizedTest(name = "{0} {1} is refused")
    @CsvSource("400, invalid_param", "401, unauthorized", "404, not_found")
    fun `other client errors mean no flow exists`(status: Int, code: String) {
        server.expect(requestTo("$BASE_URL/v2/payment_flows"))
            .andRespond(withStatus(HttpStatus.valueOf(status)).body(errorJson(status, code)).contentType(MediaType.APPLICATION_JSON))

        assertThat(provider.create(REQUEST)).isEqualTo(PaymentFlowCreateResult.Rejected(code))
    }

    @Test
    fun `no answer at all is unknown and may be re-sent with the same key`() {
        server.expect(requestTo("$BASE_URL/v2/payment_flows"))
            .andRespond { throw SocketTimeoutException("Read timed out") }

        assertThat(provider.create(REQUEST)).isEqualTo(PaymentFlowCreateResult.Unknown(sameKeyResendable = true))
    }

    @Test
    fun `a success that cannot be read is unknown, never a refusal`() {
        server.expect(requestTo("$BASE_URL/v2/payment_flows"))
            .andRespond(withSuccess("{\"object\":\"payment_flow\"", MediaType.APPLICATION_JSON))

        assertThat(provider.create(REQUEST)).isEqualTo(PaymentFlowCreateResult.Unknown(sameKeyResendable = true))
    }

    @Test
    fun `get reads every status, and an unknown one as UNKNOWN`() {
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID"))
            .andExpect(method(HttpMethod.GET))
            .andRespond(withSuccess(flowJson("succeeded", amountReceived = 1000), MediaType.APPLICATION_JSON))
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID"))
            .andRespond(withSuccess(flowJson("something_new"), MediaType.APPLICATION_JSON))

        val succeeded = (provider.get(FLOW_ID) as PaymentFlowLookupResult.Found).flow
        val unknown = (provider.get(FLOW_ID) as PaymentFlowLookupResult.Found).flow

        assertThat(succeeded.status).isEqualTo(PaymentFlowStatus.SUCCEEDED)
        assertThat(succeeded.amountReceived).isEqualTo(1000)
        assertThat(unknown.status).isEqualTo(PaymentFlowStatus.UNKNOWN)
    }

    @Test
    fun `a failed or incomplete lookup is unavailable`() {
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID"))
            .andRespond(withStatus(HttpStatus.BAD_GATEWAY))
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID"))
            .andRespond(withSuccess("{\"id\":\"$FLOW_ID\",\"status\":\"succeeded\"}", MediaType.APPLICATION_JSON))

        assertThat(provider.get(FLOW_ID)).isEqualTo(PaymentFlowLookupResult.Unavailable)
        // No livemode, amount or currency: nothing to verify against, so not usable.
        assertThat(provider.get(FLOW_ID)).isEqualTo(PaymentFlowLookupResult.Unavailable)
    }

    @Test
    fun `cancel reports what the provider said, which callers only log`() {
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID/cancel"))
            .andExpect(method(HttpMethod.POST))
            .andExpect(header("Idempotency-Key", "cancel-1"))
            .andExpect(content().json("{}"))
            .andRespond(withSuccess(flowJson("canceled"), MediaType.APPLICATION_JSON))
        // Test mode: a second cancel, and a cancel of a settled flow, answer 400 invalid_status.
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID/cancel"))
            .andRespond(withStatus(HttpStatus.BAD_REQUEST).body(errorJson(400, "invalid_status")).contentType(MediaType.APPLICATION_JSON))
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID/cancel"))
            .andRespond(withStatus(HttpStatus.INTERNAL_SERVER_ERROR))

        assertThat(provider.cancel(FLOW_ID, "cancel-1")).isEqualTo(PaymentFlowCancelResult.ACCEPTED)
        assertThat(provider.cancel(FLOW_ID, "cancel-2")).isEqualTo(PaymentFlowCancelResult.REFUSED)
        assertThat(provider.cancel(FLOW_ID, "cancel-3")).isEqualTo(PaymentFlowCancelResult.UNKNOWN)
    }

    @Test
    fun `a refund is requested in full with the key, the flow and our metadata`() {
        server.expect(once(), requestTo("$BASE_URL/v2/payment_refunds"))
            .andExpect(method(HttpMethod.POST))
            .andExpect(header("Idempotency-Key", REFUND_KEY))
            .andExpect(jsonPath("$.payment_flow_id").value(FLOW_ID))
            .andExpect(jsonPath("$.amount").value(1000))
            .andExpect(jsonPath("$.metadata.order_id").value("11"))
            .andExpect(jsonPath("$.metadata.payment_attempt_id").value("22"))
            .andExpect(jsonPath("$.metadata.refund_attempt_id").value("33"))
            .andExpect(jsonPath("$.metadata.request_key").value(REFUND_KEY))
            .andRespond(withSuccess(refundJson("succeeded"), MediaType.APPLICATION_JSON))

        val refund = (provider.createRefund(REFUND) as ProviderRefundCreateResult.Created).refund

        server.verify()
        assertThat(refund).isEqualTo(
            ProviderRefundSnapshot(
                id = REFUND_ID,
                liveMode = false,
                paymentFlowId = FLOW_ID,
                amount = 1000,
                status = ProviderRefundStatus.SUCCEEDED,
                metadataOrderId = "11",
                metadataPaymentAttemptId = "22",
                metadataRefundAttemptId = "33",
                metadataRequestKey = REFUND_KEY
            )
        )
    }

    @ParameterizedTest(name = "{0} {1} -> {2}")
    @CsvSource(
        "409, idempotency_timeout, unknown-resendable",
        "429, rate_limit, unknown-resendable",
        "503, unavailable, unknown-resendable",
        "409, idempotency_conflict, unknown",
        "500, internal_error, unknown",
        "400, already_refunded, refused",
        "400, refund_exceeds_payment, refused",
        "400, invalid_status, refused",
        "401, unauthorized, refused-credentials",
        "403, forbidden, refused-credentials"
    )
    fun `refund answers are classified like a create`(status: Int, code: String, expected: String) {
        server.expect(requestTo("$BASE_URL/v2/payment_refunds"))
            .andRespond(withStatus(HttpStatus.valueOf(status)).body(errorJson(status, code)).contentType(MediaType.APPLICATION_JSON))

        val result = provider.createRefund(REFUND)

        assertThat(result).isEqualTo(
            when (expected) {
                "unknown-resendable" -> ProviderRefundCreateResult.Unknown(sameKeyResendable = true)
                "unknown" -> ProviderRefundCreateResult.Unknown(sameKeyResendable = false)
                "refused-credentials" -> ProviderRefundCreateResult.Rejected(code, credentialsRefused = true)
                else -> ProviderRefundCreateResult.Rejected(code)
            }
        )
    }

    @Test
    fun `a refund request without an answer is unknown and may be re-sent with the same key`() {
        server.expect(requestTo("$BASE_URL/v2/payment_refunds")).andRespond { throw SocketTimeoutException("Read timed out") }

        assertThat(provider.createRefund(REFUND)).isEqualTo(ProviderRefundCreateResult.Unknown(sameKeyResendable = true))
    }

    @Test
    fun `refunds are read by id and from their flow, with every status`() {
        server.expect(requestTo("$BASE_URL/v2/payment_refunds/$REFUND_ID"))
            .andExpect(method(HttpMethod.GET))
            .andRespond(withSuccess(refundJson("requires_action"), MediaType.APPLICATION_JSON))
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID/refunds?limit=100"))
            .andExpect(method(HttpMethod.GET))
            .andRespond(
                withSuccess(
                    """{"object": "list", "has_more": false, "data": [${refundJson("pending")}, ${refundJson("canceled")}, ${refundJson("new_one")}]}""",
                    MediaType.APPLICATION_JSON
                )
            )

        val byId = (provider.getRefund(REFUND_ID) as ProviderRefundLookupResult.Found).refund
        val listed = provider.listRefunds(FLOW_ID) as ProviderRefundListResult.Found

        assertThat(byId.status).isEqualTo(ProviderRefundStatus.REQUIRES_ACTION)
        assertThat(listed.hasMore).isFalse()
        assertThat(listed.refunds.map { it.status })
            .containsExactly(ProviderRefundStatus.PENDING, ProviderRefundStatus.CANCELED, ProviderRefundStatus.UNKNOWN)
    }

    @Test
    fun `a list with an unreadable item or no has_more is no answer at all`() {
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID/refunds?limit=100"))
            .andRespond(withSuccess("""{"has_more": false, "data": [{"id": "pyr_x"}]}""", MediaType.APPLICATION_JSON))
        server.expect(requestTo("$BASE_URL/v2/payment_flows?limit=100"))
            .andRespond(withSuccess("""{"data": []}""", MediaType.APPLICATION_JSON))
        // Without `data`, or with `data: null`, it is not an empty list either.
        server.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID/refunds?limit=100"))
            .andRespond(withSuccess("""{"object": "list", "has_more": false}""", MediaType.APPLICATION_JSON))
        server.expect(requestTo("$BASE_URL/v2/payment_flows?limit=100"))
            .andRespond(withSuccess("""{"object": "list", "has_more": false, "data": null}""", MediaType.APPLICATION_JSON))

        assertThat(provider.listRefunds(FLOW_ID)).isEqualTo(ProviderRefundListResult.Unavailable)
        assertThat(provider.listFlows(null)).isEqualTo(PaymentFlowPageResult.Unavailable)
        assertThat(provider.listRefunds(FLOW_ID)).isEqualTo(ProviderRefundListResult.Unavailable)
        assertThat(provider.listFlows(null)).isEqualTo(PaymentFlowPageResult.Unavailable)
        server.verify()
    }

    @Test
    fun `flows are listed a page at a time, and a list never reaches the logs`(output: CapturedOutput) {
        server.expect(requestTo("$BASE_URL/v2/payment_flows?limit=100&starting_after=pfw_prev"))
            .andExpect(method(HttpMethod.GET))
            .andRespond(
                withSuccess("""{"object": "list", "has_more": true, "data": [${flowJson("succeeded", 1000)}]}""", MediaType.APPLICATION_JSON)
            )

        val page = provider.listFlows("pfw_prev") as PaymentFlowPageResult.Found

        assertThat(page.hasMore).isTrue()
        assertThat(page.flows.single().metadataRequestKey).isEqualTo(REQUEST_KEY)
        assertThat(output.all).doesNotContain(CLIENT_SECRET)
    }

    @Test
    fun `an event is read by id, reduced to its type, mode and resource, and the secret it carries never shows`(output: CapturedOutput) {
        server.expect(once(), requestTo("$BASE_URL/v2/events/$EVENT_ID"))
            .andExpect(method(HttpMethod.GET))
            .andRespond(withSuccess(eventJson(flowJson("succeeded", 1000)), MediaType.APPLICATION_JSON))

        val found = provider.getEvent(EVENT_ID) as ProviderEventLookupResult.Found

        assertThat(found.event).isEqualTo(
            ProviderEventSnapshot(EVENT_ID, "payment_flow.succeeded", liveMode = false, resourceObject = "payment_flow", resourceId = FLOW_ID)
        )
        assertThat(found.toString() + output.all).doesNotContain(CLIENT_SECRET)
        server.verify()
    }

    @Test
    fun `an unknown event is not found, and a failed or unreadable one is unavailable`() {
        server.expect(requestTo("$BASE_URL/v2/events/$EVENT_ID"))
            .andRespond(withStatus(HttpStatus.NOT_FOUND).contentType(MediaType.APPLICATION_JSON).body(errorJson(404, "not_found")))
        server.expect(requestTo("$BASE_URL/v2/events/$EVENT_ID")).andRespond(withStatus(HttpStatus.BAD_GATEWAY))
        server.expect(requestTo("$BASE_URL/v2/events/$EVENT_ID"))
            .andRespond(withSuccess("""{"id": "$EVENT_ID", "object": "event"}""", MediaType.APPLICATION_JSON))

        assertThat(provider.getEvent(EVENT_ID)).isEqualTo(ProviderEventLookupResult.NotFound)
        assertThat(provider.getEvent(EVENT_ID)).isEqualTo(ProviderEventLookupResult.Unavailable)
        // No type or livemode: nothing to check the delivery against.
        assertThat(provider.getEvent(EVENT_ID)).isEqualTo(ProviderEventLookupResult.Unavailable)
        server.verify()
    }

    @Test
    fun `a 429 reports PAY JP's Retry-After, in seconds or as a date, and a minute without one`() {
        val waits = mutableListOf<Duration>()
        val limitedBuilder = RestClient.builder().baseUrl(BASE_URL)
        val limitedServer = MockRestServiceServer.bindTo(limitedBuilder).build()
        val limited = PayjpPaymentFlowProvider(limitedBuilder.build(), liveMode = false) { waits += it }
        val inTwoMinutes = DateTimeFormatter.RFC_1123_DATE_TIME.format(ZonedDateTime.now(ZoneOffset.UTC).plusSeconds(120))
        limitedServer.expect(requestTo("$BASE_URL/v2/payment_flows/$FLOW_ID"))
            .andRespond(rateLimited().header("Retry-After", "7"))
        limitedServer.expect(requestTo("$BASE_URL/v2/payment_flows"))
            .andExpect(method(HttpMethod.POST))
            .andRespond(rateLimited().header("Retry-After", inTwoMinutes))
        limitedServer.expect(requestTo("$BASE_URL/v2/events/$EVENT_ID")).andRespond(rateLimited())

        assertThat(limited.get(FLOW_ID)).isEqualTo(PaymentFlowLookupResult.Unavailable)
        // Not processed or processed, the same key settles it: a re-send replays a processed request.
        assertThat(limited.create(REQUEST)).isEqualTo(PaymentFlowCreateResult.Unknown(sameKeyResendable = true))
        assertThat(limited.getEvent(EVENT_ID)).isEqualTo(ProviderEventLookupResult.Unavailable)

        assertThat(waits).hasSize(3)
        assertThat(waits[0]).isEqualTo(Duration.ofSeconds(7))
        assertThat(waits[1]).isBetween(Duration.ofSeconds(100), Duration.ofSeconds(121))
        assertThat(waits[2]).isEqualTo(Duration.ofMinutes(1))
        limitedServer.verify()
    }

    private fun rateLimited() =
        withStatus(HttpStatus.TOO_MANY_REQUESTS).contentType(MediaType.APPLICATION_JSON).body(errorJson(429, "rate_limit_exceeded"))

    /** The shape of GET /v2/events/{id} (EventResponse): the resource sits in data. */
    private fun eventJson(data: String) = """
        {
          "id": "$EVENT_ID",
          "object": "event",
          "livemode": false,
          "type": "payment_flow.succeeded",
          "pending_webhooks": 0,
          "data": $data,
          "created_at": "2026-12-12T12:25:19Z",
          "updated_at": "2026-12-12T12:25:19Z"
        }
    """.trimIndent()

    private fun refundJson(status: String) = """
        {
          "object": "payment_refund",
          "id": "$REFUND_ID",
          "livemode": false,
          "payment_flow_id": "$FLOW_ID",
          "amount": 1000,
          "status": "$status",
          "reason": null,
          "metadata": {"order_id": "11", "payment_attempt_id": "22", "refund_attempt_id": "33", "request_key": "$REFUND_KEY"},
          "created_at": "2026-12-12T12:25:19Z",
          "updated_at": "2026-12-12T12:25:19Z"
        }
    """.trimIndent()

    private fun flowJson(status: String, amountReceived: Long? = null) = """
        {
          "id": "$FLOW_ID",
          "object": "payment_flow",
          "livemode": false,
          "amount": 1000,
          "amount_capturable": 0,
          "amount_received": ${amountReceived ?: "null"},
          "currency": "jpy",
          "capture_method": "automatic",
          "status": "$status",
          "client_secret": "$CLIENT_SECRET",
          "redirect_options": {"include_client_secret": false},
          "next_action": null,
          "last_payment_error": null,
          "metadata": {"order_id": "11", "attempt_id": "22", "request_key": "$REQUEST_KEY"}
        }
    """.trimIndent()

    private fun errorJson(status: Int, code: String) =
        """{"status": $status, "code": "$code", "title": "t", "type": "https://docs.pay.jp/v2/guide/developers/error-response"}"""

    private companion object {
        const val BASE_URL = "https://api.pay.jp"
        const val FLOW_ID = "pfw_9f009c335a232ef314e01871c52f"
        const val EVENT_ID = "evnt_5c1e3b0f6a1d4e2c9b7a8f30"
        const val REQUEST_KEY = "ec-pa-22-6f1c"
        const val CLIENT_SECRET = "pfw_9f009c335a232ef314e01871c52f_secret_unit"
        val REQUEST = CreatePaymentFlowRequest(amountJpy = 1000, idempotencyKey = REQUEST_KEY, orderId = 11, paymentAttemptId = 22)
        const val REFUND_ID = "pyr_9e55c9d359855d54ec2691f5511d"
        const val REFUND_KEY = "ec-pr-33-1b2c"
        val REFUND = CreateProviderRefundRequest(
            paymentFlowId = FLOW_ID,
            amountJpy = 1000,
            idempotencyKey = REFUND_KEY,
            orderId = 11,
            paymentAttemptId = 22,
            refundAttemptId = 33
        )
    }
}
