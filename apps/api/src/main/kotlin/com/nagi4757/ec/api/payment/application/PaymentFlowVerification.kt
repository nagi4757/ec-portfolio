package com.nagi4757.ec.api.payment.application

import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider

/**
 * The server-side checks a flow must pass before it changes anything (ADR-004 B3).
 *
 * A flow id, a status or an amount from the browser or from a webhook is never acted
 * on; only a flow the server looked up itself, and only when every field below
 * matches the attempt it belongs to.
 */
object PaymentFlowVerification {
    const val CURRENCY = "jpy"
    const val CAPTURE_METHOD = "automatic"

    /**
     * The mismatches between [flow] and [attempt]; empty when the flow may be acted on.
     * [expectedFlowId] is the id stored on the attempt, or null while it is being
     * created (the metadata then ties the flow to the attempt).
     */
    fun mismatches(
        flow: PaymentFlowSnapshot,
        attempt: PaymentAttempt,
        expectedFlowId: String?,
        expectedLiveMode: Boolean
    ): List<String> = buildList {
        if (attempt.provider != PaymentProvider.PAYJP) add("attempt provider")
        if (expectedFlowId != null && flow.id != expectedFlowId) add("flow id")
        if (flow.metadataOrderId != attempt.orderId?.toString()) add("metadata order id")
        if (flow.metadataPaymentAttemptId != attempt.id?.toString()) add("metadata attempt id")
        if (attempt.providerRequestKey == null || flow.metadataRequestKey != attempt.providerRequestKey) {
            add("metadata request key")
        }
        if (flow.amount != attempt.amountJpy) add("amount")
        if (flow.status == PaymentFlowStatus.SUCCEEDED && flow.amountReceived != attempt.amountJpy) {
            add("amount received")
        }
        if (flow.currency != CURRENCY) add("currency")
        if (flow.captureMethod != CAPTURE_METHOD) add("capture method")
        if (flow.liveMode != expectedLiveMode) add("live mode")
    }
}
