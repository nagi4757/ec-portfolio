package com.nagi4757.ec.api.checkout.presentation

import com.nagi4757.ec.api.checkout.application.CheckoutCommand
import com.nagi4757.ec.api.checkout.application.CheckoutCoordinator
import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.common.config.ApiErrorCodes
import com.nagi4757.ec.api.common.config.OpenApiConfig
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.PaymentDeclinedException
import com.nagi4757.ec.api.common.error.PaymentFailedException
import com.nagi4757.ec.api.common.security.JwtUserClaims
import com.nagi4757.ec.api.order.presentation.shared.toDomain
import com.nagi4757.ec.api.order.presentation.shared.toResponse
import io.swagger.v3.oas.annotations.Operation
import io.swagger.v3.oas.annotations.responses.ApiResponse
import io.swagger.v3.oas.annotations.responses.ApiResponses
import io.swagger.v3.oas.annotations.security.SecurityRequirement
import io.swagger.v3.oas.annotations.tags.Tag
import jakarta.validation.Valid
import jakarta.validation.constraints.NotBlank
import jakarta.validation.constraints.Size
import org.springframework.beans.factory.ObjectProvider
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.security.core.context.SecurityContextHolder
import org.springframework.validation.annotation.Validated
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestHeader
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RestController
import org.springframework.web.server.ResponseStatusException

/**
 * The only way to create an order. Orders cannot be created without going through a
 * payment, so there is no unauthenticated or payment-free path to one.
 */
@RestController
@RequestMapping("/api/user/checkout")
@Validated
@Tag(name = "User - Checkout")
@SecurityRequirement(name = OpenApiConfig.BEARER_AUTH_NAME)
@ApiErrorCodes(ApiErrorCode.UNAUTHORIZED)
class CheckoutController(
    private val checkoutCoordinator: CheckoutCoordinator,
    /** Present only with `app.payment.provider=payjp`: the customer then pays in the browser. */
    private val paymentFlowCheckout: ObjectProvider<PaymentFlowCheckoutService>
) {
    @PostMapping
    @Operation(
        summary = "Pay for the current cart and create the order",
        description = "The total is computed on the server from the cart. Repeating a " +
            "request with the same Idempotency-Key replays the original outcome."
    )
    @ApiResponses(
        ApiResponse(responseCode = "201", description = "Charged and confirmed"),
        ApiResponse(
            responseCode = "200",
            description = "PAY.JP only (app.payment.provider=payjp): the order is reserved and the " +
                "browser pays the returned payment flow. The client secret is returned once, with " +
                "Cache-Control: no-store, and must not be stored or logged."
        ),
        ApiResponse(
            responseCode = "202",
            description = "The gateway did not confirm the charge. The order is reserved " +
                "and awaiting reconciliation; it has not been cancelled."
        ),
        ApiResponse(responseCode = "402", description = "DECLINED or FAILED")
    )
    @ApiErrorCodes(
        ApiErrorCode.EMPTY_CART,
        ApiErrorCode.VALIDATION_FAILED,
        ApiErrorCode.MALFORMED_REQUEST,
        ApiErrorCode.PRODUCT_NOT_FOUND,
        ApiErrorCode.PRODUCT_NOT_AVAILABLE,
        ApiErrorCode.INSUFFICIENT_STOCK,
        ApiErrorCode.PAYMENT_DECLINED,
        ApiErrorCode.PAYMENT_FAILED,
        ApiErrorCode.PAYMENT_IDEMPOTENCY_CONFLICT,
        // With PAY.JP, the per-customer call limit (ADR-004 B7).
        ApiErrorCode.TOO_MANY_REQUESTS,
        // With PAY.JP draining, a checkout with a new key.
        ApiErrorCode.NEW_PAYMENTS_SUSPENDED,
        ApiErrorCode.CART_UNAVAILABLE
    )
    fun checkout(
        @RequestHeader("Idempotency-Key")
        @NotBlank
        @Size(max = 255)
        idempotencyKey: String,
        @Valid @RequestBody request: CheckoutRequest
    ): ResponseEntity<CheckoutResponse> {
        val command = CheckoutCommand(
            userId = currentUserId(),
            shippingAddress = request.shippingAddress.toDomain(),
            paymentMethodId = request.paymentMethodId,
            idempotencyKey = idempotencyKey
        )
        paymentFlowCheckout.ifAvailable?.let { service ->
            return service.start(command).toResponseEntity(PaymentFlowCall.START)
        }

        val result = checkoutCoordinator.checkout(command)

        val body = CheckoutResponse(
            outcome = result.outcome.name,
            order = result.order.toResponse()
        )

        // An unresolved charge is reported as 202 with the reserved order attached,
        // not as an error: the order exists, holds its stock, and is awaiting
        // reconciliation.
        //
        // A declined or failed charge is raised as an ApplicationException so it
        // carries the same {code, correlationId} envelope as every other API error.
        // Returning a success-shaped body with a 402 would force clients to special
        // case this one endpoint.
        return when (result.outcome) {
            CheckoutOutcome.PAID -> ResponseEntity.status(HttpStatus.CREATED).body(body)
            CheckoutOutcome.PENDING_CONFIRMATION -> ResponseEntity.accepted().body(body)
            CheckoutOutcome.DECLINED -> throw PaymentDeclinedException()
            CheckoutOutcome.FAILED -> throw PaymentFailedException()
            CheckoutOutcome.AWAITING_PAYMENT, CheckoutOutcome.CANCELLED ->
                error("The gateway checkout does not produce ${result.outcome}")
        }
    }

    private fun currentUserId(): Long {
        val principal = SecurityContextHolder.getContext().authentication?.principal as? JwtUserClaims
            ?: throw ResponseStatusException(HttpStatus.UNAUTHORIZED, "Unauthorized")
        return principal.userId
    }
}
