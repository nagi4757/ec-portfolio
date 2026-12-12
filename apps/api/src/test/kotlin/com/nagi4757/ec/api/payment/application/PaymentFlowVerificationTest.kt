package com.nagi4757.ec.api.payment.application

import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test

/** Every field a flow must match before it may change an order (ADR-004 B3). */
class PaymentFlowVerificationTest {
    @Test
    fun `a flow that matches its attempt passes, in every status`() {
        PaymentFlowStatus.entries.forEach { status ->
            val received = if (status == PaymentFlowStatus.SUCCEEDED) 1000L else null
            assertThat(check(flow(status = status, amountReceived = received))).isEmpty()
        }
    }

    @Test
    fun `each mismatch is reported on its own`() {
        assertThat(check(flow(id = "pfw_other"))).containsExactly("flow id")
        assertThat(check(flow(orderId = "12"))).containsExactly("metadata order id")
        assertThat(check(flow(attemptId = "23"))).containsExactly("metadata attempt id")
        assertThat(check(flow(requestKey = "ec-pa-22-other"))).containsExactly("metadata request key")
        assertThat(check(flow(amount = 999))).containsExactly("amount")
        assertThat(check(flow(currency = "usd"))).containsExactly("currency")
        assertThat(check(flow(captureMethod = "manual"))).containsExactly("capture method")
        assertThat(check(flow(liveMode = true))).containsExactly("live mode")
    }

    @Test
    fun `a success must have received the full amount`() {
        assertThat(check(flow(status = PaymentFlowStatus.SUCCEEDED, amountReceived = null)))
            .containsExactly("amount received")
        assertThat(check(flow(status = PaymentFlowStatus.SUCCEEDED, amountReceived = 500)))
            .containsExactly("amount received")
    }

    @Test
    fun `an attempt of another provider, or without a recorded key, never matches`() {
        assertThat(PaymentFlowVerification.mismatches(flow(), attempt(provider = PaymentProvider.MOCK), FLOW_ID, false))
            .containsExactly("attempt provider")
        assertThat(PaymentFlowVerification.mismatches(flow(), attempt(requestKey = null), FLOW_ID, false))
            .containsExactly("metadata request key")
    }

    @Test
    fun `while creating, the flow id is not known yet and the metadata ties the flow`() {
        assertThat(PaymentFlowVerification.mismatches(flow(id = "pfw_any"), attempt(), expectedFlowId = null, expectedLiveMode = false))
            .isEmpty()
    }

    private fun check(flow: PaymentFlowSnapshot) =
        PaymentFlowVerification.mismatches(flow, attempt(), FLOW_ID, expectedLiveMode = false)

    private fun attempt(provider: PaymentProvider = PaymentProvider.PAYJP, requestKey: String? = REQUEST_KEY) = PaymentAttempt(
        id = 22,
        idempotencyKey = "checkout-key",
        requestFingerprint = "a".repeat(64),
        amountJpy = 1000,
        status = PaymentAttemptStatus.PENDING,
        externalPaymentId = FLOW_ID,
        orderId = 11,
        createdAt = null,
        updatedAt = null,
        provider = provider,
        providerRequestKey = requestKey
    )

    private fun flow(
        id: String = FLOW_ID,
        status: PaymentFlowStatus = PaymentFlowStatus.REQUIRES_PAYMENT_METHOD,
        amount: Long = 1000,
        amountReceived: Long? = null,
        currency: String = "jpy",
        captureMethod: String = "automatic",
        liveMode: Boolean = false,
        orderId: String = "11",
        attemptId: String = "22",
        requestKey: String = REQUEST_KEY
    ) = PaymentFlowSnapshot(
        id = id,
        liveMode = liveMode,
        amount = amount,
        amountReceived = amountReceived,
        currency = currency,
        captureMethod = captureMethod,
        status = status,
        metadataOrderId = orderId,
        metadataPaymentAttemptId = attemptId,
        metadataRequestKey = requestKey,
        clientSecret = null
    )

    private companion object {
        const val FLOW_ID = "pfw_9f009c335a232ef314e01871c52f"
        const val REQUEST_KEY = "ec-pa-22-6f1c"
    }
}
