package com.nagi4757.ec.api.checkout.presentation

import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.CheckoutResult
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckout
import com.nagi4757.ec.api.common.error.PaymentFailedException
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.order.domain.model.OrderStatus
import com.nagi4757.ec.api.payment.application.ClientSecret
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.springframework.http.HttpHeaders
import org.springframework.http.HttpStatus

/** What each payment-flow call answers over HTTP; every answer is `no-store`. */
class PaymentFlowResponseMappingTest {
    @Test
    fun `start and resume hand out the secret, and answer 202 when they have none`() {
        listOf(PaymentFlowCall.START, PaymentFlowCall.RESUME).forEach { call ->
            val handedOut = PaymentFlowCheckout.AwaitingPayment(ORDER, FLOW_ID, ClientSecret(SECRET)).toResponseEntity(call)
            assertThat(handedOut.statusCode).isEqualTo(HttpStatus.OK)
            assertThat(handedOut.body?.outcome).isEqualTo(CheckoutOutcome.AWAITING_PAYMENT.name)
            assertThat(handedOut.body?.payment?.clientSecret).isEqualTo(SECRET)
            assertThat(handedOut.headers.getFirst(HttpHeaders.CACHE_CONTROL)).isEqualTo("no-store")

            val without = PaymentFlowCheckout.AwaitingPayment(ORDER, FLOW_ID, null).toResponseEntity(call)
            assertThat(without.statusCode).isEqualTo(HttpStatus.ACCEPTED)
            assertThat(without.body?.payment).isNull()
            assertThat(without.headers.getFirst(HttpHeaders.CACHE_CONTROL)).isEqualTo("no-store")
        }
    }

    @Test
    fun `the status call never carries a secret`() {
        val status = PaymentFlowCheckout.AwaitingPayment(ORDER, FLOW_ID, null).toResponseEntity(PaymentFlowCall.STATUS)

        assertThat(status.statusCode).isEqualTo(HttpStatus.OK)
        assertThat(status.body?.outcome).isEqualTo(CheckoutOutcome.AWAITING_PAYMENT.name)
        assertThat(status.body?.payment).isNull()
    }

    @Test
    fun `paid is 201 only for start, and a failure is 402 except for a cancel`() {
        val paid = PaymentFlowCheckout.Settled(CheckoutResult(ORDER, CheckoutOutcome.PAID))
        assertThat(paid.toResponseEntity(PaymentFlowCall.START).statusCode).isEqualTo(HttpStatus.CREATED)
        assertThat(paid.toResponseEntity(PaymentFlowCall.RESUME).statusCode).isEqualTo(HttpStatus.OK)

        val failed = PaymentFlowCheckout.Settled(CheckoutResult(ORDER, CheckoutOutcome.FAILED))
        assertThrows<PaymentFailedException> { failed.toResponseEntity(PaymentFlowCall.RESUME) }
        assertThat(failed.toResponseEntity(PaymentFlowCall.CANCEL).body?.outcome).isEqualTo(CheckoutOutcome.CANCELLED.name)
    }

    @Test
    fun `the response object never prints the secret`() {
        assertThat(CheckoutPaymentResponse("payjp", FLOW_ID, SECRET).toString()).doesNotContain(SECRET)
    }

    private companion object {
        const val FLOW_ID = "pfw_7d84530f07983ecd1ecb31613e9e"
        const val SECRET = "pfw_7d84530f07983ecd1ecb31613e9e_secret_mapping"
        val ORDER = Order(
            id = 1,
            userId = 2,
            status = OrderStatus.PAYMENT_PENDING,
            items = emptyList(),
            totalAmount = 1000,
            createdAt = null
        )
    }
}
