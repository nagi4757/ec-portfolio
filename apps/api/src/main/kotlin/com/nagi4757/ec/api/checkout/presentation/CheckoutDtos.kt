package com.nagi4757.ec.api.checkout.presentation

import com.fasterxml.jackson.annotation.JsonInclude
import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.order.presentation.shared.OrderResponse
import com.nagi4757.ec.api.order.presentation.shared.ShippingAddressRequest
import io.swagger.v3.oas.annotations.media.Schema
import jakarta.validation.Valid
import jakarta.validation.constraints.NotBlank
import jakarta.validation.constraints.Size

/**
 * A checkout request carries no amount.
 *
 * The total is computed on the server from the cart and the product snapshot. If the
 * client could state what it pays, it could pay one yen for anything.
 */
@Schema(name = "CheckoutRequest")
data class CheckoutRequest(
    @field:Valid
    val shippingAddress: ShippingAddressRequest,

    @field:NotBlank
    @field:Size(max = 255)
    @field:Schema(
        description = "Payment method token. The mock gateway accepts mock:success, " +
            "mock:declined, mock:failed and mock:timeout."
    )
    val paymentMethodId: String
)

@Schema(name = "CheckoutResponse")
data class CheckoutResponse(
    @field:Schema(implementation = CheckoutOutcome::class)
    val outcome: String,
    val order: OrderResponse,
    @field:JsonInclude(JsonInclude.Include.NON_NULL)
    @field:Schema(description = "Present only when the customer pays the order in the browser (PAY.JP).")
    val payment: CheckoutPaymentResponse? = null
)

/**
 * What the browser needs to pay a payment flow. Returned once, by the checkout call
 * that may hand it out, with Cache-Control: no-store. The client secret must not be
 * stored, logged, or put in a URL.
 */
@Schema(name = "CheckoutPayment")
data class CheckoutPaymentResponse(
    val provider: String,
    val paymentFlowId: String,
    val clientSecret: String
) {
    override fun toString(): String = "CheckoutPaymentResponse(provider=$provider, paymentFlowId=$paymentFlowId)"
}
