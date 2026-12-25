package com.nagi4757.ec.api.common.error

import org.springframework.http.HttpStatus

enum class ApiErrorCode(
    val status: HttpStatus,
    val defaultMessage: String
) {
    VALIDATION_FAILED(HttpStatus.BAD_REQUEST, "Request validation failed"),
    MALFORMED_REQUEST(HttpStatus.BAD_REQUEST, "Malformed request"),
    BAD_REQUEST(HttpStatus.BAD_REQUEST, "Bad request"),
    UNAUTHORIZED(HttpStatus.UNAUTHORIZED, "Authentication is required"),
    ACCESS_DENIED(HttpStatus.FORBIDDEN, "Access is denied"),
    PRODUCT_NOT_FOUND(HttpStatus.NOT_FOUND, "Product was not found"),
    PRODUCT_NOT_AVAILABLE(HttpStatus.CONFLICT, "Product is not available"),
    PRODUCT_STOCK_CONFLICT(
        HttpStatus.CONFLICT,
        "Product stock was changed by another operation"
    ),
    CATEGORY_NOT_FOUND(HttpStatus.NOT_FOUND, "Category was not found"),
    USER_NOT_FOUND(HttpStatus.NOT_FOUND, "User was not found"),
    ORDER_NOT_FOUND(HttpStatus.NOT_FOUND, "Order was not found"),
    EMPTY_CART(HttpStatus.BAD_REQUEST, "Cart is empty"),
    INVALID_CART_QUANTITY(HttpStatus.BAD_REQUEST, "Cart quantity is invalid"),
    CART_UNAVAILABLE(HttpStatus.SERVICE_UNAVAILABLE, "The cart is unavailable; check it again later"),
    INSUFFICIENT_STOCK(HttpStatus.CONFLICT, "Product stock is insufficient"),
    INVALID_ORDER_STATUS(HttpStatus.BAD_REQUEST, "Order status is invalid"),
    INVALID_ORDER_TRANSITION(HttpStatus.CONFLICT, "Order status transition is not allowed"),
    ORDER_CANCELLATION_REQUIRES_REFUND(
        HttpStatus.CONFLICT,
        "A paid order cannot be cancelled without a refund"
    ),
    PAYMENT_DECLINED(HttpStatus.PAYMENT_REQUIRED, "Payment was declined"),
    PAYMENT_FAILED(HttpStatus.PAYMENT_REQUIRED, "Payment could not be processed"),
    PAYMENT_PENDING_CONFIRMATION(
        HttpStatus.ACCEPTED,
        "Payment result is not yet confirmed"
    ),
    REFUND_NOT_ELIGIBLE(
        HttpStatus.CONFLICT,
        "This order cannot be refunded in its current state"
    ),
    REFUND_FAILED(HttpStatus.CONFLICT, "The refund was refused by the provider"),
    REFUND_ATTEMPT_IN_PROGRESS(
        HttpStatus.CONFLICT,
        "A refund for this order is already in progress"
    ),
    REFUND_IDEMPOTENCY_CONFLICT(
        HttpStatus.CONFLICT,
        "Idempotency key was reused with a different refund"
    ),
    PAYMENT_ATTEMPT_IN_PROGRESS(
        HttpStatus.CONFLICT,
        "Another payment for this account is still in progress"
    ),
    PAYMENT_IDEMPOTENCY_CONFLICT(
        HttpStatus.CONFLICT,
        "Idempotency key was reused with a different request"
    ),
    EMAIL_ALREADY_EXISTS(HttpStatus.CONFLICT, "Email already exists"),
    SIGN_UP_CLOSED(HttpStatus.FORBIDDEN, "Sign-up through this endpoint is closed"),
    INVALID_CREDENTIALS(HttpStatus.UNAUTHORIZED, "Invalid credentials"),
    IDENTITY_NOT_LINKED(
        HttpStatus.UNAUTHORIZED,
        "The signed-in identity is not linked to a user"
    ),
    IDENTITY_ALREADY_LINKED(HttpStatus.CONFLICT, "The identity or the user is already linked"),
    EMAIL_NOT_VERIFIED(HttpStatus.FORBIDDEN, "The email address is not verified"),
    IDENTITY_PROVIDER_UNAVAILABLE(HttpStatus.SERVICE_UNAVAILABLE, "The identity provider is unavailable"),
    RECEIPT_NOT_AVAILABLE(HttpStatus.CONFLICT, "This order has no receipt"),
    RECEIPT_TEMPORARILY_UNAVAILABLE(HttpStatus.SERVICE_UNAVAILABLE, "The receipt cannot be issued now; try again later"),
    USER_CREATION_FAILED(HttpStatus.INTERNAL_SERVER_ERROR, "User creation failed"),
    RESOURCE_NOT_FOUND(HttpStatus.NOT_FOUND, "Resource was not found"),
    TOO_MANY_REQUESTS(HttpStatus.TOO_MANY_REQUESTS, "Too many requests; try again shortly"),
    PAYLOAD_TOO_LARGE(HttpStatus.PAYLOAD_TOO_LARGE, "Request body is too large"),
    NEW_PAYMENTS_SUSPENDED(HttpStatus.SERVICE_UNAVAILABLE, "New payments are paused; try again later"),
    CONFLICT(HttpStatus.CONFLICT, "Request conflicts with the current resource state"),
    INTERNAL_SERVER_ERROR(HttpStatus.INTERNAL_SERVER_ERROR, "An unexpected error occurred")
}
