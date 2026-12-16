package com.nagi4757.ec.api.checkout.presentation

import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.common.config.ApiErrorCodes
import com.nagi4757.ec.api.common.config.OpenApiConfig
import com.nagi4757.ec.api.common.error.ApiErrorCode
import io.swagger.v3.oas.annotations.Operation
import io.swagger.v3.oas.annotations.security.SecurityRequirement
import io.swagger.v3.oas.annotations.tags.Tag
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RestController

/**
 * The operator's way to settle a PAY.JP payment the automatic reconciliation gave up
 * on (ADR-004 B5). Present only with `app.payment.provider=payjp`; admin only.
 *
 * It looks up the order's flow and decides as the customer's status call does. It
 * never creates or cancels a flow and never returns a client secret.
 */
@RestController
@RequestMapping("/api/admin/orders/{orderId}/payment")
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
@Tag(name = "Admin - Payments")
@SecurityRequirement(name = OpenApiConfig.BEARER_AUTH_NAME)
@ApiErrorCodes(ApiErrorCode.UNAUTHORIZED, ApiErrorCode.ACCESS_DENIED, ApiErrorCode.ORDER_NOT_FOUND)
class PaymentFlowAdminController(
    private val paymentFlowCheckout: PaymentFlowCheckoutService
) {
    @PostMapping("/reconcile")
    @Operation(
        summary = "Check this order's PAY.JP payment now",
        description = "Looks up the payment flow of the order and records its outcome, as the " +
            "customer's status check does. Never creates or cancels a payment."
    )
    @ApiErrorCodes(ApiErrorCode.PAYMENT_FAILED, ApiErrorCode.TOO_MANY_REQUESTS)
    fun reconcile(@PathVariable orderId: Long): ResponseEntity<CheckoutResponse> =
        paymentFlowCheckout.reconcileForOperator(orderId).toResponseEntity(PaymentFlowCall.STATUS)
}
