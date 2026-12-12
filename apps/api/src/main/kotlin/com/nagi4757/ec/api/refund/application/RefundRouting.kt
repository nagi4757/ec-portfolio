package com.nagi4757.ec.api.refund.application

import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import org.springframework.beans.factory.ObjectProvider
import org.springframework.stereotype.Component

/**
 * Which provider returns the money for a charge. Always the provider the charge was
 * made with, as stored on it, never the configured `app.payment.provider`: switching
 * the configuration back to the mock must not send a PAY.JP charge to the mock
 * gateway, which would "refund" it without returning anything.
 */
@Component
class RefundRouting(
    private val paymentFlowRefunds: ObjectProvider<PaymentFlowRefundService>
) {
    /** The PAY.JP refund path, present only when PAY.JP is configured. */
    fun paymentFlowRefunds(): PaymentFlowRefundService? = paymentFlowRefunds.ifAvailable

    fun canRefund(provider: PaymentProvider): Boolean = when (provider) {
        // The PaymentGateway is always present (PaymentGatewayPresenceCheck).
        PaymentProvider.MOCK -> true
        PaymentProvider.PAYJP -> paymentFlowRefunds() != null
    }
}
