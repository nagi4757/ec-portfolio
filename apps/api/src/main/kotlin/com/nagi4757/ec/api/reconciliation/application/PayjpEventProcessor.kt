package com.nagi4757.ec.api.reconciliation.application

import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.ProviderEventLookupResult
import com.nagi4757.ec.api.payment.application.ProviderRefundLookupResult
import com.nagi4757.ec.api.payment.application.ReconcileOutcome
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEvent
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEventStatus
import com.nagi4757.ec.api.refund.application.RefundCoordinator
import com.nagi4757.ec.api.refund.domain.repository.RefundAttemptRepository
import org.slf4j.LoggerFactory
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.stereotype.Service

/**
 * Acts on one inbox event (ADR-004 B5). The delivery's body is never evidence:
 *
 * 1. Work a lookup could not change is skipped without asking PAY.JP: the flow or
 *    refund the delivery names is held by an attempt that is already settled (its
 *    order is still finalised, which needs no provider), or a `created` event names
 *    a flow an attempt already holds.
 * 2. Otherwise PAY.JP's own copy of the event is read. Its mode, type and resource
 *    must match the delivery; the resource id is taken from that copy.
 * 3. The resource is then looked up and decided by the same code as a status call
 *    or a refund reconcile, through the same checks and transactions. Nothing is
 *    created, cancelled or refunded, and no key is made.
 *
 * Events arrive in any order and more than once; each decision comes from the
 * resource's current state, so order and repetition change nothing.
 */
@Service
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
class PayjpEventProcessor(
    private val provider: PaymentFlowProvider,
    private val paymentAttemptRepository: PaymentAttemptRepository,
    private val refundAttemptRepository: RefundAttemptRepository,
    private val checkout: PaymentFlowCheckoutService,
    private val refunds: RefundCoordinator
) {
    private val log = LoggerFactory.getLogger(javaClass)

    fun process(event: WebhookEvent): Processed = when (event.eventType) {
        in PayjpWebhookReceiver.PAYMENT_FLOW_TYPES -> processFlowEvent(event)
        in PayjpWebhookReceiver.REFUND_TYPES -> processRefundEvent(event)
        else -> Processed(WebhookEventStatus.IGNORED, "unhandled_type")
    }

    private fun processFlowEvent(event: WebhookEvent): Processed {
        val held = event.resourceId?.let { paymentAttemptRepository.findByProviderPaymentId(PaymentProvider.PAYJP, it) }
        if (held != null && held.status.isTerminal()) {
            checkout.reconcile(requireNotNull(held.id))
            return DONE
        }
        if (held != null && event.eventType == FLOW_CREATED) return DONE

        val flowId = when (val confirmed = confirm(event, FLOW_OBJECT)) {
            is Confirmation.Confirmed -> confirmed.resourceId
            is Confirmation.Refused -> return confirmed.processed
        }
        return checkout.reconcileFlow(flowId).toProcessed()
    }

    private fun processRefundEvent(event: WebhookEvent): Processed {
        val held = event.resourceId?.let(refundAttemptRepository::findByPayjpRefundId)
        if (held != null && held.status.isTerminal()) {
            refunds.reconcileAutomatically(requireNotNull(held.id))
            return DONE
        }

        val refundId = when (val confirmed = confirm(event, REFUND_OBJECT)) {
            is Confirmation.Confirmed -> confirmed.resourceId
            is Confirmation.Refused -> return confirmed.processed
        }
        val attempt = refundAttemptRepository.findByPayjpRefundId(refundId)
            ?: when (val lookup = provider.getRefund(refundId)) {
                ProviderRefundLookupResult.Unavailable -> return retry("refund_unavailable")
                // A refund whose answer was lost: its metadata names the attempt, and
                // the request key it echoes ties it to this database.
                is ProviderRefundLookupResult.Found ->
                    lookup.refund.metadataRefundAttemptId?.toLongOrNull()
                        ?.let(refundAttemptRepository::findById)
                        ?.takeIf { it.providerRequestKey != null && it.providerRequestKey == lookup.refund.metadataRequestKey }
            }
            ?: return Processed(WebhookEventStatus.IGNORED, "not_ours")
        return refunds.reconcileAutomatically(requireNotNull(attempt.id)).toProcessed()
    }

    private fun confirm(event: WebhookEvent, expectedObject: String): Confirmation {
        val copy = when (val lookup = provider.getEvent(event.eventId)) {
            is ProviderEventLookupResult.Found -> lookup.event
            ProviderEventLookupResult.NotFound -> return Confirmation.Refused(ignored(event, "event_not_found"))
            ProviderEventLookupResult.Unavailable -> return Confirmation.Refused(retry("event_unavailable"))
        }
        val resourceId = copy.resourceId
        return when {
            copy.liveMode != provider.liveMode -> Confirmation.Refused(ignored(event, "livemode"))
            copy.id != event.eventId || copy.type != event.eventType || copy.resourceObject != expectedObject ||
                resourceId == null || (event.resourceId != null && event.resourceId != resourceId) ->
                Confirmation.Refused(ignored(event, "event_mismatch"))
            else -> Confirmation.Confirmed(resourceId)
        }
    }

    private fun ignored(event: WebhookEvent, code: String): Processed {
        log.warn("PAY.JP event {} is not acted on ({})", event.eventId, code)
        return Processed(WebhookEventStatus.IGNORED, code)
    }

    private fun retry(code: String) = Processed(WebhookEventStatus.PENDING, code)

    private fun ReconcileOutcome.toProcessed(): Processed = when (this) {
        ReconcileOutcome.SETTLED, ReconcileOutcome.OPEN -> DONE
        ReconcileOutcome.UNDECIDED -> retry("undecided")
        ReconcileOutcome.NOT_OURS -> Processed(WebhookEventStatus.IGNORED, "not_ours")
    }

    private sealed interface Confirmation {
        data class Confirmed(val resourceId: String) : Confirmation
        data class Refused(val processed: Processed) : Confirmation
    }

    private companion object {
        const val FLOW_CREATED = "payment_flow.created"
        const val FLOW_OBJECT = "payment_flow"
        const val REFUND_OBJECT = "payment_refund"
        val DONE = Processed(WebhookEventStatus.DONE, null)
    }
}

/** What processing decided: a final status, or PENDING to try again later, with a short reason. */
data class Processed(val status: WebhookEventStatus, val code: String?)
