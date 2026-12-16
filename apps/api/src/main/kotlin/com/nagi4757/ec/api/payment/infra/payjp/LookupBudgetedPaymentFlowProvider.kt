package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.CreateProviderRefundRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCancelResult
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowPageResult
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import com.nagi4757.ec.api.payment.application.ProviderEventLookupResult
import com.nagi4757.ec.api.payment.application.ProviderRefundCreateResult
import com.nagi4757.ec.api.payment.application.ProviderRefundListResult
import com.nagi4757.ec.api.payment.application.ProviderRefundLookupResult

/**
 * Caps every lookup sent to the provider, from all callers and all API tasks together
 * ([ProviderCallLimit.PROVIDER_LOOKUP]). A lookup over the cap is not sent and answers
 * "unavailable", which every caller already treats as no answer: nothing changes.
 *
 * Requests that act (create, cancel, refund) are never held back here. Each is sent
 * only after its send claim was recorded, and refusing one after the claim would
 * leave the claim without a request; their callers are limited before they start.
 */
class LookupBudgetedPaymentFlowProvider(
    private val delegate: PaymentFlowProvider,
    private val limiter: ProviderCallLimiter
) : PaymentFlowProvider {
    override val liveMode: Boolean get() = delegate.liveMode

    override fun create(request: CreatePaymentFlowRequest): PaymentFlowCreateResult = delegate.create(request)

    override fun cancel(paymentFlowId: String, idempotencyKey: String): PaymentFlowCancelResult =
        delegate.cancel(paymentFlowId, idempotencyKey)

    override fun createRefund(request: CreateProviderRefundRequest): ProviderRefundCreateResult =
        delegate.createRefund(request)

    override fun get(paymentFlowId: String): PaymentFlowLookupResult =
        if (admitted()) delegate.get(paymentFlowId) else PaymentFlowLookupResult.Unavailable

    override fun listFlows(startingAfter: String?): PaymentFlowPageResult =
        if (admitted()) delegate.listFlows(startingAfter) else PaymentFlowPageResult.Unavailable

    override fun getRefund(refundId: String): ProviderRefundLookupResult =
        if (admitted()) delegate.getRefund(refundId) else ProviderRefundLookupResult.Unavailable

    override fun listRefunds(paymentFlowId: String): ProviderRefundListResult =
        if (admitted()) delegate.listRefunds(paymentFlowId) else ProviderRefundListResult.Unavailable

    override fun getEvent(eventId: String): ProviderEventLookupResult =
        if (admitted()) delegate.getEvent(eventId) else ProviderEventLookupResult.Unavailable

    private fun admitted(): Boolean = limiter.tryAcquire(ProviderCallLimit.PROVIDER_LOOKUP, ALL_TASKS)

    private companion object {
        const val ALL_TASKS = "all"
    }
}
