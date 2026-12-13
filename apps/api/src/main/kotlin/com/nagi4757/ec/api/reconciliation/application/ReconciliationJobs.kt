package com.nagi4757.ec.api.reconciliation.application

import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import com.nagi4757.ec.api.payment.application.ReconcileOutcome
import com.nagi4757.ec.api.payment.infra.payjp.PayjpProperties
import com.nagi4757.ec.api.reconciliation.domain.model.ReconcileItem
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEvent
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEventStatus
import com.nagi4757.ec.api.reconciliation.domain.repository.ReconciliationQueue
import com.nagi4757.ec.api.reconciliation.domain.repository.WebhookEventRepository
import com.nagi4757.ec.api.refund.application.RefundCoordinator
import org.slf4j.LoggerFactory
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.stereotype.Service
import java.time.Duration

/**
 * The two automatic jobs of ADR-004 B5, on the existing API and database only.
 *
 * - [processInbox]: webhook events, through [PayjpEventProcessor].
 * - [reconcileOpenAttempts]: PAY.JP payments and refunds left undecided or
 *   unfinalised, whether or not a webhook ever arrived. This is what recovers a
 *   payment made while the server was stopped: PAY.JP stops delivering after three
 *   retries, and reconciliation never depends on a delivery.
 *
 * Both are bounded: a batch size per run, one item at a time, a shared limit on the
 * items all API tasks handle per minute ([ProviderCallLimit.AUTOMATIC]), and every
 * item claimed in the database first, with a growing delay and a maximum number of
 * tries. A restart resumes from the database and never starts a burst beyond one
 * batch. They only look up: no create, cancel or refund request, no new key, and no
 * outcome or stock change from time alone.
 */
@Service
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
class ReconciliationJobs(
    properties: PayjpProperties,
    private val inbox: WebhookEventRepository,
    private val queue: ReconciliationQueue,
    private val processor: PayjpEventProcessor,
    private val checkout: PaymentFlowCheckoutService,
    private val refunds: RefundCoordinator,
    private val limiter: ProviderCallLimiter
) {
    private val log = LoggerFactory.getLogger(javaClass)
    private val jobs = properties.jobs

    /** Processes up to one batch of due inbox events; returns how many were worked on. */
    fun processInbox(): Int {
        var handled = 0
        for (event in inbox.findDue(jobs.inboxBatchSize)) {
            if (!admitted()) break
            if (!inbox.claim(event, backoff(event.attempts, jobs.inboxRetryBase, jobs.inboxRetryMax))) continue
            handled++
            val processed = try {
                processor.process(event)
            } catch (error: RuntimeException) {
                // Only the type: messages are not ours to vouch for.
                log.error("PAY.JP event {} failed to process ({})", event.eventId, error.javaClass.simpleName)
                Processed(WebhookEventStatus.PENDING, error.javaClass.simpleName.take(CODE_LENGTH))
            }
            settle(event, processed)
        }
        return handled
    }

    /** Checks up to one batch of due payments and one of due refunds; returns how many. */
    fun reconcileOpenAttempts(): Int {
        val payments = run(queue.duePayments(jobs.reconcileBatchSize, jobs.reconcileMinAge, jobs.reconcileMaxChecks), "payment attempt", queue::claimPayment) {
            checkout.reconcile(it)
        }
        val refundCount = run(queue.dueRefunds(jobs.reconcileBatchSize, jobs.reconcileMinAge, jobs.reconcileMaxChecks), "refund attempt", queue::claimRefund) {
            refunds.reconcileAutomatically(it)
        }
        return payments + refundCount
    }

    private fun run(
        items: List<ReconcileItem>,
        label: String,
        claim: (ReconcileItem, Duration) -> Boolean,
        check: (Long) -> ReconcileOutcome
    ): Int {
        var handled = 0
        for (item in items) {
            if (!admitted()) break
            if (!claim(item, backoff(item.checks, jobs.reconcileRetryBase, jobs.reconcileRetryMax))) continue
            handled++
            val outcome = try {
                check(item.id)
            } catch (error: RuntimeException) {
                log.error("Reconciliation of {} {} failed ({})", label, item.id, error.javaClass.simpleName)
                ReconcileOutcome.UNDECIDED
            }
            val unresolved = outcome == ReconcileOutcome.UNDECIDED || outcome == ReconcileOutcome.OPEN
            if (unresolved && item.checks + 1 >= jobs.reconcileMaxChecks) {
                log.error(
                    "{} {} is still {} after {} automatic checks; no more checks, left for the customer or an operator",
                    label.replaceFirstChar { it.uppercase() },
                    item.id,
                    outcome,
                    item.checks + 1
                )
            } else {
                log.info("Reconciliation of {} {}: {} (check {})", label, item.id, outcome, item.checks + 1)
            }
        }
        return handled
    }

    private fun settle(event: WebhookEvent, processed: Processed) {
        if (processed.status != WebhookEventStatus.PENDING) {
            inbox.finish(event.id, processed.status, processed.code)
            return
        }
        val code = processed.code ?: "undecided"
        if (event.attempts + 1 >= jobs.inboxMaxAttempts) {
            inbox.finish(event.id, WebhookEventStatus.FAILED, code)
            log.error("PAY.JP event {} gave up after {} attempts ({}); left for an operator", event.eventId, event.attempts + 1, code)
        } else {
            inbox.recordRetry(event.id, code)
        }
    }

    private fun admitted(): Boolean = limiter.tryAcquire(ProviderCallLimit.AUTOMATIC, ALL_TASKS)

    private companion object {
        const val ALL_TASKS = "all"
        const val CODE_LENGTH = 64

        /** base, 2 x base, 4 x base, ... up to max. */
        fun backoff(done: Int, base: Duration, max: Duration): Duration {
            val factor = 1L shl done.coerceIn(0, 20)
            return base.multipliedBy(factor).coerceAtMost(max)
        }
    }
}
