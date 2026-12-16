package com.nagi4757.ec.api.payment.infra

import com.nagi4757.ec.api.payment.domain.model.PaymentAttempt
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.model.PaymentProvider
import com.nagi4757.ec.api.payment.domain.model.ProviderRequestState
import com.nagi4757.ec.api.payment.domain.repository.AppliedPaymentResult
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.payment.domain.repository.ProviderPaymentIdOutcome
import com.nagi4757.ec.api.payment.domain.repository.ProviderPaymentIdRecord
import com.nagi4757.ec.api.payment.domain.repository.ProviderRequestClaim
import com.nagi4757.ec.api.payment.infra.mapper.PaymentAttemptMapper
import com.nagi4757.ec.api.payment.infra.mapper.PaymentAttemptRecord
import org.springframework.stereotype.Repository

@Repository
class MyBatisPaymentAttemptRepository(
    private val mapper: PaymentAttemptMapper
) : PaymentAttemptRepository {
    override fun createPending(
        idempotencyKey: String,
        requestFingerprint: String,
        amountJpy: Long,
        orderId: Long,
        provider: PaymentProvider
    ): PaymentAttempt {
        val pending = PaymentAttempt(
            id = null,
            idempotencyKey = idempotencyKey,
            requestFingerprint = requestFingerprint,
            amountJpy = amountJpy,
            status = PaymentAttemptStatus.PENDING,
            externalPaymentId = null,
            orderId = orderId,
            createdAt = null,
            updatedAt = null,
            provider = provider
        )
        val record = pending.toRecord()
        check(mapper.insertPaymentAttempt(record) == 1) { "Failed to create payment attempt" }

        return mapper.selectByIdempotencyKey(idempotencyKey)?.toDomain()
            ?: error("Created payment attempt could not be reloaded")
    }

    override fun findByIdempotencyKey(idempotencyKey: String): PaymentAttempt? =
        mapper.selectByIdempotencyKey(idempotencyKey)?.toDomain()

    override fun findById(id: Long): PaymentAttempt? = mapper.selectById(id)?.toDomain()

    override fun findActiveByUserId(userId: Long): PaymentAttempt? =
        mapper.selectActiveByUserId(userId)?.toDomain()

    override fun findSuccessfulByOrderId(orderId: Long): PaymentAttempt? =
        mapper.selectSuccessfulByOrderId(orderId)?.toDomain()

    override fun findByOrderId(orderId: Long): PaymentAttempt? =
        mapper.selectByOrderId(orderId)?.toDomain()

    override fun findByProviderPaymentId(provider: PaymentProvider, externalPaymentId: String): PaymentAttempt? =
        mapper.selectByProviderPaymentId(provider.code, externalPaymentId)?.toDomain()

    override fun claimProviderRequest(id: Long, requestKey: String): ProviderRequestClaim {
        val granted = mapper.updateProviderRequestClaim(id, requestKey) == 1
        return ProviderRequestClaim(attempt = reload(id), granted = granted)
    }

    override fun markProviderRequestResendable(id: Long) {
        mapper.updateProviderRequestResendable(id)
    }

    override fun blockProviderRequest(id: Long) {
        check(mapper.updateProviderRequestBlocked(id) == 1) { "Payment attempt $id could not be blocked" }
    }

    override fun recordProviderPaymentId(id: Long, externalPaymentId: String): ProviderPaymentIdRecord {
        val stored = mapper.updateProviderPaymentId(id, externalPaymentId) == 1
        val attempt = reload(id)
        val outcome = when {
            stored -> ProviderPaymentIdOutcome.RECORDED
            attempt.status.isTerminal() -> ProviderPaymentIdOutcome.CLOSED
            attempt.externalPaymentId == externalPaymentId -> ProviderPaymentIdOutcome.ALREADY_RECORDED
            else -> ProviderPaymentIdOutcome.CONFLICT
        }
        return ProviderPaymentIdRecord(attempt = attempt, outcome = outcome)
    }

    override fun closeWithoutProviderPayment(id: Long): Boolean =
        mapper.updateClosedWithoutProviderPayment(id) == 1

    private fun reload(id: Long): PaymentAttempt =
        mapper.selectById(id)?.toDomain() ?: error("Payment attempt $id could not be reloaded")

    override fun applyResult(
        id: Long,
        status: PaymentAttemptStatus,
        externalPaymentId: String?
    ): AppliedPaymentResult {
        require(status != PaymentAttemptStatus.PENDING) { "Payment result status must not be PENDING" }

        // The statement only matches a non-terminal attempt. Zero rows therefore
        // means another writer settled it first, so the stored outcome wins and this
        // caller adopts it rather than overwriting it or failing.
        val applied = mapper.updatePaymentAttemptResult(id, status.name, externalPaymentId) == 1
        val attempt = mapper.selectById(id)?.toDomain()
            ?: error("Payment attempt $id could not be reloaded")

        return AppliedPaymentResult(attempt = attempt, applied = applied)
    }

    private fun PaymentAttempt.toRecord() = PaymentAttemptRecord(
        id = id,
        idempotencyKey = idempotencyKey,
        requestFingerprint = requestFingerprint,
        amountJpy = amountJpy,
        status = status.name,
        externalPaymentId = externalPaymentId,
        orderId = orderId,
        createdAt = createdAt,
        updatedAt = updatedAt,
        provider = provider.code,
        providerRequestKey = providerRequestKey,
        providerRequestSentAt = providerRequestSentAt,
        providerRequestState = providerRequestState?.name
    )

    private fun PaymentAttemptRecord.toDomain() = PaymentAttempt(
        id = id,
        idempotencyKey = idempotencyKey,
        requestFingerprint = requestFingerprint,
        amountJpy = amountJpy,
        status = PaymentAttemptStatus.valueOf(status),
        externalPaymentId = externalPaymentId,
        orderId = orderId,
        createdAt = createdAt,
        updatedAt = updatedAt,
        provider = PaymentProvider.fromCode(provider),
        providerRequestKey = providerRequestKey,
        providerRequestSentAt = providerRequestSentAt,
        providerRequestState = providerRequestState?.let(ProviderRequestState::valueOf)
    )
}
