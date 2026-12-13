package com.nagi4757.ec.api.reconciliation.application

import com.nagi4757.ec.api.reconciliation.domain.repository.ReconciliationQueue
import org.slf4j.LoggerFactory
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.boot.context.event.ApplicationReadyEvent
import org.springframework.context.event.EventListener
import org.springframework.stereotype.Component

/**
 * With the mock provider, PAY.JP attempts left open are not looked after: their
 * payment-status, resume and cancel paths, the webhook and the jobs exist only with
 * `app.payment.provider=payjp`. Nothing changes them here; startup says so, so that a
 * switch made before the drain finished (ADR-004, docs/payjp-demo-activation.md) is
 * seen at once. Switching back to PAY.JP resumes their reconciliation.
 */
@Component
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "mock")
class PayjpLeftoverCheck(private val queue: ReconciliationQueue) {
    private val log = LoggerFactory.getLogger(javaClass)

    @EventListener(ApplicationReadyEvent::class)
    fun report() {
        val open = try {
            queue.openAttempts()
        } catch (error: RuntimeException) {
            log.warn("Open PAY.JP attempts could not be counted ({})", error.javaClass.simpleName)
            return
        }
        if (!open.none) {
            log.error(
                "{} PAY.JP payment and {} refund attempts are open while the provider is the mock; " +
                    "they stay as they are until PAY.JP is switched back on",
                open.payments,
                open.refunds
            )
        }
    }
}
