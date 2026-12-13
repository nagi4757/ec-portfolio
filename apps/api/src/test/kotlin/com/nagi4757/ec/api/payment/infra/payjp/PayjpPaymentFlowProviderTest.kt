package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowStatus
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
        const val REQUEST_KEY = "ec-pa-22-6f1c"
        const val CLIENT_SECRET = "pfw_9f009c335a232ef314e01871c52f_secret_unit"
        val REQUEST = CreatePaymentFlowRequest(amountJpy = 1000, idempotencyKey = REQUEST_KEY, orderId = 11, paymentAttemptId = 22)
    }
}
