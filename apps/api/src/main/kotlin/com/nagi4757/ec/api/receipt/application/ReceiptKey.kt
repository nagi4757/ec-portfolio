package com.nagi4757.ec.api.receipt.application

import com.nagi4757.ec.api.receipt.domain.model.Receipt
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage
import java.nio.ByteBuffer
import java.security.MessageDigest

/**
 * The storage key of a receipt: `receipts/v1/{order}/{language}-{SHA-256 of what is printed}.pdf`.
 *
 * The same content always has the same key, so repeated and concurrent requests meet
 * on one object, and a refunded order never gets the PDF made before the refund.
 */
object ReceiptKey {
    /** Raise it with every change of the layout or the texts, so PDFs of the old one are not reused. */
    private const val LAYOUT = "v1"

    fun of(receipt: Receipt, language: ReceiptLanguage): String =
        "receipts/$LAYOUT/${receipt.orderId}/${language.code}-${digest(receipt)}.pdf"

    private fun digest(receipt: Receipt): String {
        val sha256 = MessageDigest.getInstance("SHA-256")
        // Each field length-prefixed, so no two different receipts share an encoding.
        fields(receipt).forEach { field ->
            val bytes = field.toByteArray(Charsets.UTF_8)
            sha256.update(ByteBuffer.allocate(Int.SIZE_BYTES).putInt(bytes.size).array())
            sha256.update(bytes)
        }
        return sha256.digest().joinToString("") { "%02x".format(it) }
    }

    private fun fields(receipt: Receipt): List<String> = buildList {
        add(receipt.orderId.toString())
        add(receipt.memberName)
        add(receipt.orderedAt.toString())
        add(receipt.paidAt.toString())
        add(receipt.totalAmount.toString())
        add(receipt.refund?.refundedAt.toString())
        add(receipt.refund?.amount.toString())
        receipt.lines.forEach { line ->
            add(line.name)
            add(line.price.toString())
            add(line.quantity.toString())
            add(line.lineAmount.toString())
        }
    }
}
