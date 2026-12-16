package com.nagi4757.ec.api.reconciliation.application

import com.nagi4757.ec.api.payment.infra.payjp.PayjpProperties
import org.slf4j.LoggerFactory
import org.springframework.boot.autoconfigure.condition.ConditionalOnExpression
import org.springframework.context.annotation.Configuration
import org.springframework.scheduling.annotation.EnableScheduling
import org.springframework.scheduling.annotation.SchedulingConfigurer
import org.springframework.scheduling.config.FixedDelayTask
import org.springframework.scheduling.config.ScheduledTaskRegistrar

/**
 * Runs [ReconciliationJobs] with a fixed delay after each run ends, on Spring's single
 * scheduler thread: the two jobs never overlap within an API task. Only with PAY.JP
 * and `app.payment.payjp.jobs.enabled` (on by default; tests call the jobs directly).
 */
@Configuration
@EnableScheduling
@ConditionalOnExpression("'\${app.payment.provider:}' == 'payjp' and \${app.payment.payjp.jobs.enabled:true}")
class ReconciliationScheduling(
    private val properties: PayjpProperties,
    private val jobs: ReconciliationJobs
) : SchedulingConfigurer {
    private val log = LoggerFactory.getLogger(javaClass)

    override fun configureTasks(registrar: ScheduledTaskRegistrar) {
        val settings = properties.jobs
        registrar.addFixedDelayTask(FixedDelayTask(guarded("inbox", jobs::processInbox), settings.inboxInterval, settings.initialDelay))
        registrar.addFixedDelayTask(
            FixedDelayTask(guarded("reconciliation", jobs::reconcileOpenAttempts), settings.reconcileInterval, settings.initialDelay)
        )
    }

    /** A failed run is logged and the next one runs on schedule. */
    private fun guarded(name: String, job: () -> Int) = Runnable {
        try {
            job()
        } catch (error: RuntimeException) {
            log.error("The PAY.JP {} job failed ({})", name, error.javaClass.simpleName)
        }
    }
}
