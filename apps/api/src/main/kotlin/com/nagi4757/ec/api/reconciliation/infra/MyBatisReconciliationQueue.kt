package com.nagi4757.ec.api.reconciliation.infra

import com.nagi4757.ec.api.reconciliation.domain.model.ReconcileItem
import com.nagi4757.ec.api.reconciliation.domain.repository.OpenPayjpAttempts
import com.nagi4757.ec.api.reconciliation.domain.repository.ReconciliationQueue
import com.nagi4757.ec.api.reconciliation.infra.mapper.ReconciliationMapper
import org.springframework.stereotype.Repository
import java.time.Duration

@Repository
class MyBatisReconciliationQueue(
    private val mapper: ReconciliationMapper
) : ReconciliationQueue {
    override fun duePayments(limit: Int, minAge: Duration, maxChecks: Int): List<ReconcileItem> =
        mapper.selectDuePaymentAttempts(limit, minAge.seconds, maxChecks).map { ReconcileItem(it.id, it.orderId, it.checks) }

    override fun dueRefunds(limit: Int, minAge: Duration, maxChecks: Int): List<ReconcileItem> =
        mapper.selectDueRefundAttempts(limit, minAge.seconds, maxChecks).map { ReconcileItem(it.id, it.orderId, it.checks) }

    override fun openAttempts(): OpenPayjpAttempts =
        OpenPayjpAttempts(mapper.countOpenPaymentAttempts(), mapper.countOpenRefundAttempts())

    override fun claimPayment(item: ReconcileItem, nextCheckDelay: Duration): Boolean =
        mapper.updatePaymentAttemptReconcileClaim(item.id, item.checks, nextCheckDelay.seconds) == 1

    override fun claimRefund(item: ReconcileItem, nextCheckDelay: Duration): Boolean =
        mapper.updateRefundAttemptReconcileClaim(item.id, item.checks, nextCheckDelay.seconds) == 1
}
