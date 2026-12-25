package com.nagi4757.ec.api.receipt.domain.model

import java.time.ZonedDateTime

/** The languages a receipt is printed in, the same as the Store's. */
enum class ReceiptLanguage(val code: String) {
    JA("ja"),
    KO("ko");

    companion object {
        fun fromCode(code: String): ReceiptLanguage? = entries.firstOrNull { it.code == code }
    }
}

/**
 * What a receipt prints, and nothing else: the member's name is the only personal
 * data in it. The names and prices of the lines are the ones stored with the order.
 */
data class Receipt(
    val orderId: Long,
    val memberName: String,
    val orderedAt: ZonedDateTime?,
    val paidAt: ZonedDateTime?,
    val lines: List<ReceiptLine>,
    val totalAmount: Long,
    /** The completed refund of the whole order, or null. */
    val refund: ReceiptRefund?
)

data class ReceiptLine(
    val name: String,
    val price: Long,
    val quantity: Int,
    val lineAmount: Long
)

data class ReceiptRefund(
    val refundedAt: ZonedDateTime?,
    val amount: Long
)
