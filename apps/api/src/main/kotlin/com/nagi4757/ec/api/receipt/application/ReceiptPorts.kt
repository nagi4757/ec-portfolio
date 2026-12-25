package com.nagi4757.ec.api.receipt.application

import com.nagi4757.ec.api.receipt.domain.model.Receipt
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage
import java.time.Instant

fun interface ReceiptRenderer {
    /** The receipt as a PDF document. Never fails on a character it cannot print. */
    fun render(receipt: Receipt, language: ReceiptLanguage): ByteArray
}

/**
 * Where the PDFs are kept for a short time. The database holds the facts: a stored
 * PDF may disappear at any time and is then made again.
 *
 * Every method throws [ReceiptStorageException] when the storage gives no clear
 * answer; a missing permission is never read as "not stored".
 */
interface ReceiptStorage {
    fun exists(key: String): Boolean

    /** Stores [pdf] unless [key] is stored already: the first one stays, and both callers succeed. */
    fun storeIfAbsent(key: String, pdf: ByteArray)

    /** A link that downloads [key] as [fileName], for whoever holds it, until it expires. */
    fun link(key: String, fileName: String): ReceiptLink
}

data class ReceiptLink(val url: String, val expiresAt: Instant) {
    /** Never prints the link: it needs no sign-in. */
    override fun toString(): String = "ReceiptLink(expiresAt=$expiresAt)"
}

/** The message names the operation and the error code only. */
class ReceiptStorageException(message: String) : RuntimeException(message)
