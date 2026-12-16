package com.nagi4757.ec.api.reconciliation.infra.mapper

import org.apache.ibatis.annotations.Mapper
import org.apache.ibatis.annotations.Param

@Mapper
interface ReconciliationMapper {
    fun insertWebhookEvent(
        @Param("eventId") eventId: String,
        @Param("eventType") eventType: String,
        @Param("liveMode") liveMode: Boolean,
        @Param("resourceId") resourceId: String?,
        @Param("status") status: String,
        @Param("lastError") lastError: String?
    ): Int

    fun selectWebhookEventByEventId(eventId: String): WebhookEventRecord?
    fun countOpenPaymentAttempts(): Int
    fun countOpenRefundAttempts(): Int
    fun selectDueWebhookEvents(@Param("limit") limit: Int, @Param("maxAttempts") maxAttempts: Int): List<WebhookEventRecord>
    fun selectExhaustedWebhookEvents(@Param("limit") limit: Int, @Param("maxAttempts") maxAttempts: Int): List<WebhookEventRecord>
    fun updateWebhookEventClaim(
        @Param("id") id: Long,
        @Param("attempts") attempts: Int,
        @Param("maxAttempts") maxAttempts: Int,
        @Param("leaseSeconds") leaseSeconds: Long
    ): Int
    fun updateWebhookEventFinished(
        @Param("id") id: Long,
        @Param("claimedAttempt") claimedAttempt: Int,
        @Param("status") status: String,
        @Param("code") code: String?
    ): Int
    fun updateWebhookEventRetry(
        @Param("id") id: Long,
        @Param("claimedAttempt") claimedAttempt: Int,
        @Param("code") code: String,
        @Param("delaySeconds") delaySeconds: Long
    ): Int

    fun selectDuePaymentAttempts(
        @Param("limit") limit: Int,
        @Param("minAgeSeconds") minAgeSeconds: Long,
        @Param("maxChecks") maxChecks: Int
    ): List<ReconcileItemRecord>
    fun selectDueRefundAttempts(
        @Param("limit") limit: Int,
        @Param("minAgeSeconds") minAgeSeconds: Long,
        @Param("maxChecks") maxChecks: Int
    ): List<ReconcileItemRecord>
    fun updatePaymentAttemptReconcileClaim(
        @Param("id") id: Long,
        @Param("checks") checks: Int,
        @Param("delaySeconds") delaySeconds: Long
    ): Int
    fun updateRefundAttemptReconcileClaim(
        @Param("id") id: Long,
        @Param("checks") checks: Int,
        @Param("delaySeconds") delaySeconds: Long
    ): Int
}

data class WebhookEventRecord(
    var id: Long = 0,
    val eventId: String = "",
    val eventType: String = "",
    val resourceId: String? = null,
    val status: String = "PENDING",
    val attempts: Int = 0
)

data class ReconcileItemRecord(
    var id: Long = 0,
    val orderId: Long = 0,
    val checks: Int = 0
)
