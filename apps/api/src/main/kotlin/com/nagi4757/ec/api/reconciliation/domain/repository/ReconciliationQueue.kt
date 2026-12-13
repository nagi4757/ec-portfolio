package com.nagi4757.ec.api.reconciliation.domain.repository

import com.nagi4757.ec.api.reconciliation.domain.model.ReconcileItem
import java.time.Duration

/**
 * The PAY.JP attempts the automatic reconciliation may check (ADR-004 B5), and the
 * claim of one check. Every check is claimed in the database before the provider is
 * asked: it counts the check and moves the next one ahead, so concurrent API tasks
 * never check the same attempt at once and a pass that dies never repeats at once.
 */
interface ReconciliationQueue {
    /**
     * Payment attempts with something to look up or finalise, due and under [maxChecks],
     * older than [minAge]:
     * - open, with a stored flow or a create that was sent;
     * - settled while the order is still PAYMENT_PENDING (T3 not done).
     */
    fun duePayments(limit: Int, minAge: Duration, maxChecks: Int): List<ReconcileItem>

    /**
     * Refund attempts of PAY.JP charges, as above:
     * - unsettled, with a stored refund id or a request that was sent;
     * - settled, the order's newest, while the order is still REFUND_PENDING (R3 not done).
     */
    fun dueRefunds(limit: Int, minAge: Duration, maxChecks: Int): List<ReconcileItem>

    fun claimPayment(item: ReconcileItem, nextCheckDelay: Duration): Boolean

    fun claimRefund(item: ReconcileItem, nextCheckDelay: Duration): Boolean

    /**
     * Every PAY.JP payment and refund attempt not finished yet, whatever its age or
     * check count: what must reach zero before the provider may leave PAY.JP.
     */
    fun openAttempts(): OpenPayjpAttempts
}

data class OpenPayjpAttempts(val payments: Int, val refunds: Int) {
    val none: Boolean get() = payments == 0 && refunds == 0
}
