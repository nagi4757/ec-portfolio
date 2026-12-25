package com.nagi4757.ec.api.common.error

open class ApplicationException(
    val errorCode: ApiErrorCode,
    message: String = errorCode.defaultMessage
) : RuntimeException(message)

class ResourceNotFoundException(
    errorCode: ApiErrorCode
) : ApplicationException(errorCode)

class EmptyCartException : ApplicationException(ApiErrorCode.EMPTY_CART)

class InvalidCartQuantityException : ApplicationException(ApiErrorCode.INVALID_CART_QUANTITY)

class InsufficientStockException : ApplicationException(ApiErrorCode.INSUFFICIENT_STOCK)

/** The cart's store did not answer in time or refused the call. A change may still have been applied. */
class CartUnavailableException : ApplicationException(ApiErrorCode.CART_UNAVAILABLE)

class ProductNotAvailableException : ApplicationException(ApiErrorCode.PRODUCT_NOT_AVAILABLE)

/**
 * A stock change has to name the stock it replaces. Without that, a deliberate change
 * cannot be told apart from a value the form loaded before checkout or a refund moved it.
 */
class IncompleteStockChangeException : ApplicationException(
    ApiErrorCode.VALIDATION_FAILED,
    "stockQuantity and expectedStockQuantity must be sent together"
)

/**
 * The stock is no longer what the admin changed it from: checkout, a cancellation or a
 * refund moved it first. Writing the new value anyway would silently undo theirs.
 */
class ProductStockConflictException : ApplicationException(ApiErrorCode.PRODUCT_STOCK_CONFLICT)

class InvalidOrderStatusException : ApplicationException(ApiErrorCode.INVALID_ORDER_STATUS)

class InvalidOrderTransitionException : ApplicationException(ApiErrorCode.INVALID_ORDER_TRANSITION)

/**
 * A paid order may only leave the system through a refund, which this phase does
 * not implement. Cancelling without one would leave the customer charged for an
 * order that no longer exists, so the request fails closed instead.
 */
class OrderCancellationRequiresRefundException :
    ApplicationException(ApiErrorCode.ORDER_CANCELLATION_REQUIRES_REFUND)

class PaymentDeclinedException : ApplicationException(ApiErrorCode.PAYMENT_DECLINED)

class PaymentFailedException : ApplicationException(ApiErrorCode.PAYMENT_FAILED)

/**
 * The gateway did not tell us whether the charge happened. The order stays
 * reserved so it can be reconciled; it is never silently cancelled.
 */
class PaymentPendingConfirmationException :
    ApplicationException(ApiErrorCode.PAYMENT_PENDING_CONFIRMATION)

/**
 * A different, unsettled payment already exists for this customer. Starting another
 * one could charge them twice, so the second request is refused rather than queued.
 */
/**
 * Only an order that is paid and still in the warehouse can be refunded here.
 * Shipped and delivered orders need the goods back first, which is a return
 * workflow rather than a refund.
 */
class RefundNotEligibleException : ApplicationException(ApiErrorCode.REFUND_NOT_ELIGIBLE)

class RefundFailedException : ApplicationException(ApiErrorCode.REFUND_FAILED)

class RefundAttemptInProgressException :
    ApplicationException(ApiErrorCode.REFUND_ATTEMPT_IN_PROGRESS)

class RefundIdempotencyConflictException :
    ApplicationException(ApiErrorCode.REFUND_IDEMPOTENCY_CONFLICT)

class PaymentAttemptInProgressException :
    ApplicationException(ApiErrorCode.PAYMENT_ATTEMPT_IN_PROGRESS)

class PaymentIdempotencyConflictException :
    ApplicationException(ApiErrorCode.PAYMENT_IDEMPOTENCY_CONFLICT)

class EmailAlreadyExistsException : ApplicationException(ApiErrorCode.EMAIL_ALREADY_EXISTS)

class SignUpClosedException : ApplicationException(ApiErrorCode.SIGN_UP_CLOSED)

class InvalidCredentialsException : ApplicationException(ApiErrorCode.INVALID_CREDENTIALS)

class UserCreationFailedException : ApplicationException(ApiErrorCode.USER_CREATION_FAILED)

/**
 * A call that would reach the payment provider was refused by the server's own limit
 * (or the limit could not be read). Nothing was changed; the caller may try again later.
 */
class TooManyRequestsException : ApplicationException(ApiErrorCode.TOO_MANY_REQUESTS)

class PayloadTooLargeException : ApplicationException(ApiErrorCode.PAYLOAD_TOO_LARGE)

/**
 * The external identity is already linked to a user, or the user already has an
 * identity at that issuer. A link is never replaced silently.
 */
class IdentityAlreadyLinkedException : ApplicationException(ApiErrorCode.IDENTITY_ALREADY_LINKED)

/**
 * PAY.JP is draining: no new checkout starts. Nothing was reserved; orders already
 * open keep their payment-status, resume, cancel and refunds.
 */
class NewPaymentsSuspendedException : ApplicationException(ApiErrorCode.NEW_PAYMENTS_SUSPENDED)

/**
 * A new checkout names a payment method of another provider than the one this API
 * runs: a store built for PAY.JP against the mock, or the reverse. Refused before
 * anything is reserved, so the same key can be sent again once the two agree.
 */
class PaymentMethodProviderMismatchException : ApplicationException(
    ApiErrorCode.VALIDATION_FAILED,
    "paymentMethodId does not belong to the configured payment provider"
)
