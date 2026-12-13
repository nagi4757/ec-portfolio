package com.nagi4757.ec.api.reconciliation.application

import com.nagi4757.ec.api.checkout.application.PaymentFlowCheckoutService
import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import com.nagi4757.ec.api.payment.application.ReconcileOutcome
import com.nagi4757.ec.api.payment.infra.payjp.PayjpProperties
import com.nagi4757.ec.api.reconciliation.domain.model.ReconcileItem
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEvent
import com.nagi4757.ec.api.reconciliation.domain.model.WebhookEventStatus
import com.nagi4757.ec.api.reconciliation.domain.repository.OpenPayjpAttempts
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
 * item claimed in the database first, with a maximum number of tries that holds
 * across restarts. A restart resumes from the database and never starts a burst
 * beyond one batch. They only look up: no create, cancel or refund request, no new
 * key, and no outcome or stock change from time alone.
 *
 * An inbox event is held by its claim for [PayjpProperties.Jobs.claimLease] and
 * finished only by the claim that is still its latest, so a worker that was overtaken
 * never overwrites a newer result. A reconciliation check writes nothing of its own:
 * the outcome goes through the same conditional writes as a customer's call.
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
    private val draining = !properties.newCheckoutsEnabled

    /** The open counts last reported while draining; the scheduler has one thread. */
    private var lastDrainReport: OpenPayjpAttempts? = null

    /** Processes up to one batch of due inbox events; returns how many were worked on. */
    fun processInbox(): Int {
        failAbandoned()
        var handled = 0
        for (event in inbox.findDue(jobs.inboxBatchSize, jobs.inboxMaxAttempts)) {
            if (!admitted()) break
            if (!inbox.claim(event, jobs.claimLease, jobs.inboxMaxAttempts)) continue
            handled++
            val processed = try {
                processor.process(event)
            } catch (error: RuntimeException) {
                // Only the type: messages are not ours to vouch for.
                log.error("PAY.JP event {} failed to process ({})", event.eventId, error.javaClass.simpleName)
                Processed(WebhookEventStatus.PENDING, error.javaClass.simpleName.take(CODE_LENGTH))
            }
            settle(event, event.attempts + 1, processed)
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
        if (draining) reportDrain()
        return payments + refundCount
    }

    /**
     * While PAY.JP drains, says how many attempts are still open, each time the count
     * changes. Zero is the condition for switching the provider to the mock.
     */
    private fun reportDrain() {
        val open = queue.openAttempts()
        if (open == lastDrainReport) return
        lastDrainReport = open
        if (open.none) {
            log.info("PAY.JP drain: no open payment or refund attempt is left; the provider may be switched to the mock")
        } else {
            log.info("PAY.JP drain: {} payment and {} refund attempts are still open", open.payments, open.refunds)
        }
    }

    /**
     * Events whose last allowed attempt was claimed but never finished (the worker
     * died after its claim): FAILED, once their lease has ended. Nothing about the
     * payment or refund changes; their own reconciliation and the operator's
     * reconcile still apply.
     */
    private fun failAbandoned() {
        for (event in inbox.findExhausted(jobs.inboxBatchSize, jobs.inboxMaxAttempts)) {
            if (inbox.finish(event.id, event.attempts, WebhookEventStatus.FAILED, ABANDONED)) {
                log.error(
                    "PAY.JP event {} ({}, resource {}) used its {} attempts without finishing; left for an operator",
                    event.eventId,
                    event.eventType,
                    event.resourceId,
                    event.attempts
                )
            }
        }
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
            val number = item.checks + 1
            val last = number >= jobs.reconcileMaxChecks
            if (last) {
                // Before the check: if this process dies during it, the log still says
                // that automation is done with this attempt.
                log.warn("Last automatic check of {} {} (order {})", label, item.id, item.orderId)
            }
            val outcome = try {
                check(item.id)
            } catch (error: RuntimeException) {
                log.error("Reconciliation of {} {} (order {}) failed ({})", label, item.id, item.orderId, error.javaClass.simpleName)
                ReconcileOutcome.UNDECIDED
            }
            val unresolved = outcome == ReconcileOutcome.UNDECIDED || outcome == ReconcileOutcome.OPEN
            if (unresolved && last) {
                log.error(
                    "{} {} (order {}) is still {} after {} automatic checks; left for the customer or an operator",
                    label.replaceFirstChar { it.uppercase() },
                    item.id,
                    item.orderId,
                    outcome,
                    number
                )
            } else {
                log.info("Reconciliation of {} {} (order {}): {} (check {})", label, item.id, item.orderId, outcome, number)
            }
        }
        return handled
    }

    private fun settle(event: WebhookEvent, claimedAttempt: Int, processed: Processed) {
        val applied = when {
            processed.status != WebhookEventStatus.PENDING ->
                inbox.finish(event.id, claimedAttempt, processed.status, processed.code)
            claimedAttempt >= jobs.inboxMaxAttempts -> {
                val code = processed.code ?: UNDECIDED
                inbox.finish(event.id, claimedAttempt, WebhookEventStatus.FAILED, code).also { failed ->
                    if (failed) {
                        log.error("PAY.JP event {} gave up after {} attempts ({}); left for an operator", event.eventId, claimedAttempt, code)
                    }
                }
            }
            else -> inbox.recordRetry(
                event.id,
                claimedAttempt,
                processed.code ?: UNDECIDED,
                backoff(claimedAttempt - 1, jobs.inboxRetryBase, jobs.inboxRetryMax)
            )
        }
        if (!applied) {
            // Its lease ended and another worker claimed the event: that worker's
            // result stands. What this one did went through the same idempotent writes.
            log.info("PAY.JP event {}: attempt {} was superseded by a later claim; its result is not recorded", event.eventId, claimedAttempt)
        }
    }

    private fun admitted(): Boolean = limiter.tryAcquire(ProviderCallLimit.AUTOMATIC, ALL_TASKS)

    private companion object {
        const val ALL_TASKS = "all"
        const val CODE_LENGTH = 64
        const val UNDECIDED = "undecided"
        const val ABANDONED = "attempts_exhausted"

        /** base, 2 x base, 4 x base, ... up to max. */
        fun backoff(done: Int, base: Duration, max: Duration): Duration {
            val factor = 1L shl done.coerceIn(0, 20)
            return base.multipliedBy(factor).coerceAtMost(max)
        }
    }
}
