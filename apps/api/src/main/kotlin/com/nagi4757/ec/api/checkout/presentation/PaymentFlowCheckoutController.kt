package com.nagi4757.ec.api.checkout.presentation

import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckout
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.common.config.ApiErrorCodes
import com.nagi4757.ec.api.common.config.OpenApiConfig
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.PaymentFailedException
import com.nagi4757.ec.api.common.security.JwtUserClaims
import com.nagi4757.ec.api.order.presentation.shared.toResponse
import io.swagger.v3.oas.annotations.Operation
import io.swagger.v3.oas.annotations.security.SecurityRequirement
import io.swagger.v3.oas.annotations.tags.Tag
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.http.CacheControl
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.security.core.context.SecurityContextHolder
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RestController
import org.springframework.web.server.ResponseStatusException

/**
 * The second step of a browser-paid checkout (ADR-004). Present only with
 * `app.payment.provider=payjp`.
 *
 * Every call decides from the server's own lookup of the flow stored on the order's
 * attempt; nothing the browser reports about the payment is used. Only `resume`
 * returns a client secret, to the order's owner, as the checkout call does.
 */
@RestController
@RequestMapping("/api/user/checkout/{orderId}")
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
@Tag(name = "User - Checkout")
@SecurityRequirement(name = OpenApiConfig.BEARER_AUTH_NAME)
@ApiErrorCodes(ApiErrorCode.UNAUTHORIZED, ApiErrorCode.ORDER_NOT_FOUND, ApiErrorCode.TOO_MANY_REQUESTS)
class PaymentFlowCheckoutController(
    private val paymentFlowCheckout: PaymentFlowCheckoutService
) {
    @PostMapping("/payment-status")
    @Operation(
        summary = "Settle the order from the provider's view of its payment",
        description = "Called after the browser returns from the payment, on reload, or to check again. " +
            "200 PAID or AWAITING_PAYMENT, 202 while the outcome is unknown, 402 when the payment was cancelled."
    )
    @ApiErrorCodes(ApiErrorCode.PAYMENT_FAILED)
    fun paymentStatus(@PathVariable orderId: Long): ResponseEntity<CheckoutResponse> =
        paymentFlowCheckout.refresh(currentUserId(), orderId).toResponseEntity(PaymentFlowCall.STATUS)

    @PostMapping("/resume")
    @Operation(
        summary = "Hand the open payment of a reserved order out again",
        description = "For a page that lost the client secret: a reload, or the return from 3-D Secure. " +
            "200 AWAITING_PAYMENT with the payment (client secret, Cache-Control: no-store; never store or " +
            "log it), 200 PAID, 202 while the outcome is unknown, 402 when the payment was cancelled."
    )
    @ApiErrorCodes(ApiErrorCode.PAYMENT_FAILED)
    fun resume(@PathVariable orderId: Long): ResponseEntity<CheckoutResponse> =
        paymentFlowCheckout.resume(currentUserId(), orderId).toResponseEntity(PaymentFlowCall.RESUME)

    @PostMapping("/cancel")
    @Operation(
        summary = "Abandon the payment of a reserved order",
        description = "The flow is cancelled at the provider and decided by its final state: 200 CANCELLED " +
            "with the stock returned, 200 PAID if the payment completed first, 202 if it cannot be decided yet."
    )
    fun cancel(@PathVariable orderId: Long): ResponseEntity<CheckoutResponse> =
        paymentFlowCheckout.cancel(currentUserId(), orderId).toResponseEntity(PaymentFlowCall.CANCEL)

    private fun currentUserId(): Long {
        val principal = SecurityContextHolder.getContext().authentication?.principal as? JwtUserClaims
            ?: throw ResponseStatusException(HttpStatus.UNAUTHORIZED, "Unauthorized")
        return principal.userId
    }
}

/** Which call a payment-flow result answers; the HTTP mapping differs slightly. */
internal enum class PaymentFlowCall { START, RESUME, STATUS, CANCEL }

/**
 * One mapping for every call. Every response is `no-store`: two of them carry
 * a client secret, and the others describe a payment in progress.
 */
internal fun PaymentFlowCheckout.toResponseEntity(call: PaymentFlowCall): ResponseEntity<CheckoutResponse> {
    val noStore = CacheControl.noStore()
    return when (this) {
        is PaymentFlowCheckout.AwaitingPayment -> {
            val payment = clientSecret?.let {
                CheckoutPaymentResponse(provider = PAYJP, paymentFlowId = paymentFlowId, clientSecret = it.value)
            }
            if ((call == PaymentFlowCall.START || call == PaymentFlowCall.RESUME) && payment == null) {
                // Start and resume must hand out a payable flow; without its secret
                // there is nothing for the browser to do yet.
                ResponseEntity.accepted().cacheControl(noStore)
                    .body(CheckoutResponse(CheckoutOutcome.PENDING_CONFIRMATION.name, order.toResponse()))
            } else {
                ResponseEntity.ok().cacheControl(noStore)
                    .body(CheckoutResponse(CheckoutOutcome.AWAITING_PAYMENT.name, order.toResponse(), payment))
            }
        }
        is PaymentFlowCheckout.Pending -> ResponseEntity.accepted().cacheControl(noStore)
            .body(CheckoutResponse(CheckoutOutcome.PENDING_CONFIRMATION.name, order.toResponse()))
        is PaymentFlowCheckout.Settled -> when (result.outcome) {
            CheckoutOutcome.PAID -> ResponseEntity
                .status(if (call == PaymentFlowCall.START) HttpStatus.CREATED else HttpStatus.OK)
                .cacheControl(noStore)
                .body(CheckoutResponse(CheckoutOutcome.PAID.name, order.toResponse()))
            CheckoutOutcome.FAILED, CheckoutOutcome.DECLINED ->
                if (call == PaymentFlowCall.CANCEL) {
                    ResponseEntity.ok().cacheControl(noStore)
                        .body(CheckoutResponse(CheckoutOutcome.CANCELLED.name, order.toResponse()))
                } else {
                    throw PaymentFailedException()
                }
            CheckoutOutcome.PENDING_CONFIRMATION, CheckoutOutcome.AWAITING_PAYMENT, CheckoutOutcome.CANCELLED ->
                ResponseEntity.accepted().cacheControl(noStore)
                    .body(CheckoutResponse(CheckoutOutcome.PENDING_CONFIRMATION.name, order.toResponse()))
        }
    }
}

private const val PAYJP = "payjp"
