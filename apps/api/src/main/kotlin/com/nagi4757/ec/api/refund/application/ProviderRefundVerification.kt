package com.nagi4757.ec.api.refund.application

import com.nagi4757.ec.api.payment.application.ProviderRefundSnapshot
import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.refund.domain.model.RefundAttempt

/**
 * The checks a provider refund must pass before it may change a refund attempt
 * (ADR-004 B4). Everything is compared with what the server stored; nothing from the
 * refund is trusted on its own.
 *
 * A refund object has no currency. The currency, with the rest of the flow, is
 * checked on the flow before the refund is requested.
 */
object ProviderRefundVerification {
    fun mismatches(
        refund: ProviderRefundSnapshot,
        attempt: RefundAttempt,
        charge: PaymentAttempt,
        expectedRefundId: String?,
        expectedLiveMode: Boolean
    ): List<String> = buildList {
        if (expectedRefundId != null && refund.id != expectedRefundId) add("refund id")
        if (refund.paymentFlowId != charge.externalPaymentId) add("flow id")
        if (refund.amount != attempt.amountJpy || attempt.amountJpy != charge.amountJpy) add("amount")
        if (refund.metadataOrderId != attempt.orderId.toString()) add("metadata order id")
        if (refund.metadataPaymentAttemptId != charge.id?.toString()) add("metadata payment attempt id")
        if (refund.metadataRefundAttemptId != attempt.id?.toString()) add("metadata refund attempt id")
        val key = attempt.providerRequestKey
        if (key == null || refund.metadataRequestKey != key) add("metadata request key")
        if (refund.liveMode != expectedLiveMode) add("live mode")
    }
}
