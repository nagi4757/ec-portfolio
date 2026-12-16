package com.nagi4757.ec.api.payment.infra.mapper

import org.apache.ibatis.annotations.Mapper
import org.apache.ibatis.annotations.Param
import java.time.LocalDateTime

@Mapper
interface PaymentAttemptMapper {
    fun insertPaymentAttempt(record: PaymentAttemptRecord): Int
    fun selectByIdempotencyKey(idempotencyKey: String): PaymentAttemptRecord?
    fun selectById(id: Long): PaymentAttemptRecord?
    fun selectActiveByUserId(userId: Long): PaymentAttemptRecord?
    fun selectSuccessfulByOrderId(orderId: Long): PaymentAttemptRecord?
    fun selectByOrderId(orderId: Long): PaymentAttemptRecord?
    fun selectByProviderPaymentId(
        @Param("provider") provider: String,
        @Param("externalPaymentId") externalPaymentId: String
    ): PaymentAttemptRecord?
    fun updateProviderRequestClaim(@Param("id") id: Long, @Param("requestKey") requestKey: String): Int
    fun updateProviderRequestResendable(id: Long): Int
    fun updateProviderRequestBlocked(id: Long): Int
    fun updateProviderPaymentId(@Param("id") id: Long, @Param("externalPaymentId") externalPaymentId: String): Int
    fun updateClosedWithoutProviderPayment(id: Long): Int
    fun updatePaymentAttemptResult(
        @Param("id") id: Long,
        @Param("status") status: String,
        @Param("externalPaymentId") externalPaymentId: String?
    ): Int
}

data class PaymentAttemptRecord(
    var id: Long? = null,
    val idempotencyKey: String = "",
    val requestFingerprint: String = "",
    val amountJpy: Long = 0,
    val status: String = "PENDING",
    val externalPaymentId: String? = null,
    val orderId: Long? = null,
    val createdAt: LocalDateTime? = null,
    val updatedAt: LocalDateTime? = null,
    val provider: String = "mock",
    val providerRequestKey: String? = null,
    val providerRequestSentAt: LocalDateTime? = null,
    val providerRequestState: String? = null
)
