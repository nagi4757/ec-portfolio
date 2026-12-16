package com.nagi4757.ec.api.refund.application

import com.nagi4757.ec.api.order.domain.model.OrderStatus
import com.nagi4757.ec.api.payment.application.ProviderRefundSnapshot
import com.nagi4757.ec.api.payment.application.ProviderRefundStatus
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import com.nagi4757.ec.api.refund.domain.model.RefundAttempt
import com.nagi4757.ec.api.refund.domain.model.RefundAttemptStatus
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test

/** Every field a provider refund must match before it may change a refund attempt. */
class ProviderRefundVerificationTest {
    @Test
    fun `a refund that matches its attempt and charge passes, whatever its status`() {
        ProviderRefundStatus.entries.forEach { status ->
            assertThat(check(refund(status = status))).isEmpty()
        }
    }

    @Test
    fun `each mismatch is reported on its own`() {
        assertThat(check(refund(id = "pyr_other"), expectedRefundId = REFUND_ID)).containsExactly("refund id")
        assertThat(check(refund(flowId = "pfw_other"))).containsExactly("flow id")
        assertThat(check(refund(amount = 999))).containsExactly("amount")
        assertThat(check(refund(orderId = "12"))).containsExactly("metadata order id")
        assertThat(check(refund(paymentAttemptId = "23"))).containsExactly("metadata payment attempt id")
        assertThat(check(refund(refundAttemptId = "34"))).containsExactly("metadata refund attempt id")
        assertThat(check(refund(requestKey = "ec-pr-33-other"))).containsExactly("metadata request key")
        assertThat(check(refund(liveMode = true))).containsExactly("live mode")
    }

    @Test
    fun `an attempt without a recorded key, or a refund without metadata, never matches`() {
        assertThat(ProviderRefundVerification.mismatches(refund(), attempt(requestKey = null), charge(), null, false))
            .containsExactly("metadata request key")
        assertThat(check(refund(orderId = null, paymentAttemptId = null, refundAttemptId = null, requestKey = null)))
            .containsExactly("metadata order id", "metadata payment attempt id", "metadata refund attempt id", "metadata request key")
    }

    @Test
    fun `only a full refund of the charge matches`() {
        assertThat(ProviderRefundVerification.mismatches(refund(), attempt(), charge(amount = 2000), null, false))
            .containsExactly("amount")
    }

    private fun check(refund: ProviderRefundSnapshot, expectedRefundId: String? = null) =
        ProviderRefundVerification.mismatches(refund, attempt(), charge(), expectedRefundId, expectedLiveMode = false)

    private fun attempt(requestKey: String? = REQUEST_KEY) = RefundAttempt(
        id = 33,
        idempotencyKey = "refund-key",
        requestFingerprint = "a".repeat(64),
        orderId = 11,
        paymentAttemptId = 22,
        amountJpy = 1000,
        status = RefundAttemptStatus.UNKNOWN,
        externalRefundId = null,
        orderStatusBefore = OrderStatus.PENDING,
        createdAt = null,
        updatedAt = null,
        providerRequestKey = requestKey
    )

    private fun charge(amount: Long = 1000) = PaymentAttempt(
        id = 22,
        idempotencyKey = "checkout-key",
        requestFingerprint = "b".repeat(64),
        amountJpy = amount,
        status = PaymentAttemptStatus.SUCCESS,
        externalPaymentId = FLOW_ID,
        orderId = 11,
        createdAt = null,
        updatedAt = null,
        provider = PaymentProvider.PAYJP,
        providerRequestKey = "ec-pa-22-6f1c"
    )

    private fun refund(
        id: String = REFUND_ID,
        flowId: String = FLOW_ID,
        amount: Long = 1000,
        status: ProviderRefundStatus = ProviderRefundStatus.SUCCEEDED,
        liveMode: Boolean = false,
        orderId: String? = "11",
        paymentAttemptId: String? = "22",
        refundAttemptId: String? = "33",
        requestKey: String? = REQUEST_KEY
    ) = ProviderRefundSnapshot(
        id = id,
        liveMode = liveMode,
        paymentFlowId = flowId,
        amount = amount,
        status = status,
        metadataOrderId = orderId,
        metadataPaymentAttemptId = paymentAttemptId,
        metadataRefundAttemptId = refundAttemptId,
        metadataRequestKey = requestKey
    )

    private companion object {
        const val FLOW_ID = "pfw_7d84530f07983ecd1ecb31613e9e"
        const val REFUND_ID = "pyr_9e55c9d359855d54ec2691f5511d"
        const val REQUEST_KEY = "ec-pr-33-1b2c"
    }
}
