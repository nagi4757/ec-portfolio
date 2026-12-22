package com.nagi4757.ec.api.checkout.presentation

import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.CheckoutResult
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckout
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.order.domain.model.OrderStatus
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.mockito.Mockito.mock
import org.mockito.Mockito.`when`
import org.springframework.http.HttpStatus

/** The operator's close answers as the customer's cancel does (#193). */
class PaymentFlowAdminControllerTest {
    private val checkout = mock(PaymentFlowCheckoutService::class.java)
    private val controller = PaymentFlowAdminController(checkout)

    @Test
    fun `a closed payment is 200 CANCELLED, not a 402 payment failure`() {
        `when`(checkout.closeForOperator(ORDER.id!!))
            .thenReturn(PaymentFlowCheckout.Settled(CheckoutResult(ORDER, CheckoutOutcome.FAILED)))

        val response = controller.cancel(ORDER.id!!)

        assertThat(response.statusCode).isEqualTo(HttpStatus.OK)
        assertThat(response.body?.outcome).isEqualTo(CheckoutOutcome.CANCELLED.name)
    }

    @Test
    fun `a payment completed before the close is 200 PAID, and an undecided one 202`() {
        `when`(checkout.closeForOperator(ORDER.id!!))
            .thenReturn(PaymentFlowCheckout.Settled(CheckoutResult(ORDER, CheckoutOutcome.PAID)))
        assertThat(controller.cancel(ORDER.id!!).body?.outcome).isEqualTo(CheckoutOutcome.PAID.name)

        `when`(checkout.closeForOperator(ORDER.id!!)).thenReturn(PaymentFlowCheckout.Pending(ORDER))
        assertThat(controller.cancel(ORDER.id!!).statusCode).isEqualTo(HttpStatus.ACCEPTED)
    }

    private companion object {
        val ORDER = Order(
            id = 41,
            userId = 2,
            status = OrderStatus.PAYMENT_PENDING,
            items = emptyList(),
            totalAmount = 1000,
            createdAt = null
        )
    }
}
