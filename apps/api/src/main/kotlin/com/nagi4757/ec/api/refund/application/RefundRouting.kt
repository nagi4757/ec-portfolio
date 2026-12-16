package com.nagi4757.ec.api.refund.application

import com.nagi4757.ec.api.payment.application.PaymentGateway
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import org.springframework.beans.factory.ObjectProvider
import org.springframework.stereotype.Component

/**
 * Which provider returns the money for a charge. Always the provider the charge was
 * made with, as stored on it, never the configured `app.payment.provider`: switching
 * the configuration back to the mock must not send a PAY.JP charge to the mock
 * gateway, which would "refund" it without returning anything. Nor does a mock
 * charge go anywhere when only PAY.JP is configured: no gateway exists then.
 */
@Component
class RefundRouting(
    private val paymentGateways: ObjectProvider<PaymentGateway>,
    private val paymentFlowRefunds: ObjectProvider<PaymentFlowRefundService>
) {
    /** The mock refund path, present only with `app.payment.provider=mock`. */
    fun paymentGateway(): PaymentGateway? = paymentGateways.ifAvailable

    /** The PAY.JP refund path, present only when PAY.JP is configured. */
    fun paymentFlowRefunds(): PaymentFlowRefundService? = paymentFlowRefunds.ifAvailable

    fun canRefund(provider: PaymentProvider): Boolean = when (provider) {
        PaymentProvider.MOCK -> paymentGateway() != null
        PaymentProvider.PAYJP -> paymentFlowRefunds() != null
    }
}
