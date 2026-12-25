package com.nagi4757.ec.api.receipt.infra.pdf

import com.nagi4757.ec.api.receipt.application.ReceiptRenderer
import com.nagi4757.ec.api.receipt.domain.model.Receipt
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLine
import org.apache.pdfbox.pdmodel.PDDocument
import org.apache.pdfbox.pdmodel.PDPage
import org.apache.pdfbox.pdmodel.PDPageContentStream
import org.apache.pdfbox.pdmodel.common.PDRectangle
import org.apache.pdfbox.pdmodel.graphics.state.PDExtendedGraphicsState
import org.apache.pdfbox.util.Matrix
import java.awt.Color
import java.io.ByteArrayOutputStream
import java.text.NumberFormat
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Draws a receipt on A4 pages. Every page carries a large DEMO mark and says that no
 * payment was made; there is no seller name, address or registration number, because
 * there is no seller.
 */
class PdfBoxReceiptRenderer : ReceiptRenderer {
    override fun render(receipt: Receipt, language: ReceiptLanguage): ByteArray =
        PDDocument().use { document ->
            ReceiptFonts(document, language).use { fonts ->
                document.documentInformation.title = "DEMO receipt ${receipt.orderId}"
                document.documentCatalog.language = language.code
                Drawing(document, fonts, ReceiptTexts.of(language)).use { it.draw(receipt) }
                ByteArrayOutputStream().also(document::save).toByteArray()
            }
        }

    private class Drawing(
        private val document: PDDocument,
        private val fonts: ReceiptFonts,
        private val texts: ReceiptTexts
    ) : AutoCloseable {
        private lateinit var content: PDPageContentStream
        private var y = 0f

        fun draw(receipt: Receipt) {
            newPage()
            text(texts.title, LEFT, y, 24f)
            right(texts.orderNumber(receipt.orderId), RIGHT, y, 11f)
            y -= 40
            fonts.wrap(texts.addressee(receipt.memberName), 16f, WIDTH).forEach { line ->
                text(line, LEFT, y, 16f)
                y -= 22
            }
            y -= 14
            text(texts.amountLabel, LEFT, y, 11f, GREY)
            right(money(receipt.totalAmount), RIGHT, y - 4, 26f)
            y -= 18
            rule(1.2f)
            y -= 22
            pair(texts.orderedAt, time(receipt.orderedAt))
            pair(texts.paidAt, time(receipt.paidAt))
            pair(texts.method, texts.demoPayment)
            receipt.refund?.let { refund ->
                y -= 6
                refundBox(money(refund.amount), time(refund.refundedAt), money(receipt.totalAmount - refund.amount))
            }
            y -= 14
            tableHead()
            receipt.lines.forEach(::row)
            y -= 6
            text(texts.total, LEFT, y, 12f)
            right(money(receipt.totalAmount), RIGHT, y, 14f)
        }

        private fun newPage() {
            if (this::content.isInitialized) content.close()
            val page = PDPage(PDRectangle.A4)
            document.addPage(page)
            content = PDPageContentStream(document, page)
            watermark()
            fill(0f, HEIGHT - 58, PDRectangle.A4.width, 58f, RED)
            text("DEMO", LEFT, HEIGHT - 44, 38f, Color.WHITE)
            text(texts.notice, LEFT + 136, HEIGHT - 27, 10.5f, Color.WHITE)
            text(texts.noticeDetail, LEFT + 136, HEIGHT - 43, 9f, Color.WHITE)
            text(texts.footer, LEFT, 34f, 8.5f, GREY)
            y = HEIGHT - 104
        }

        /** DEMO across the page, light enough to read through. */
        private fun watermark() {
            content.saveGraphicsState()
            content.setGraphicsStateParameters(PDExtendedGraphicsState().apply { nonStrokingAlphaConstant = 0.10f })
            content.setNonStrokingColor(RED)
            fonts.show(content, "DEMO", 190f, Matrix.getRotateInstance(Math.toRadians(52.0), 175f, 165f))
            content.restoreGraphicsState()
        }

        private fun refundBox(amount: String, at: String, kept: String) {
            val height = 66f
            content.setStrokingColor(RED)
            content.setLineWidth(1.6f)
            content.addRect(LEFT, y - height + 14, WIDTH, height)
            content.stroke()
            text(texts.refunded, LEFT + 14, y - 26, 24f, RED)
            right(texts.refundAmount(amount), RIGHT - 14, y - 4, 11f)
            right(texts.refundedAt(at), RIGHT - 14, y - 21, 11f)
            right(texts.kept(kept), RIGHT - 14, y - 38, 11f)
            y -= height + 6
        }

        private fun tableHead() {
            text(texts.item, LEFT, y, 10f, GREY)
            right(texts.price, PRICE, y, 10f, GREY)
            right(texts.quantity, QUANTITY, y, 10f, GREY)
            right(texts.lineAmount, RIGHT, y, 10f, GREY)
            y -= 8
            rule(0.6f)
            y -= 18
        }

        private fun row(line: ReceiptLine) {
            val name = fonts.wrap(line.name, 11f, PRICE - LEFT - 90)
            if (y - name.size * LEADING < BOTTOM) {
                newPage()
                tableHead()
            }
            right(money(line.price), PRICE, y, 11f)
            right(line.quantity.toString(), QUANTITY, y, 11f)
            right(money(line.lineAmount), RIGHT, y, 11f)
            name.forEach { part ->
                text(part, LEFT, y, 11f)
                y -= LEADING
            }
            y += LEADING - 9
            rule(0.3f)
            y -= 18
        }

        private fun pair(label: String, value: String) {
            text(label, LEFT, y, 11f, GREY)
            text(value, LEFT + 110, y, 11f)
            y -= 18
        }

        private fun text(value: String, x: Float, y: Float, size: Float, color: Color = Color.BLACK) {
            content.setNonStrokingColor(color)
            fonts.show(content, value, size, Matrix.getTranslateInstance(x, y))
        }

        private fun right(value: String, x: Float, y: Float, size: Float, color: Color = Color.BLACK) =
            text(value, x - fonts.width(value, size), y, size, color)

        private fun rule(width: Float) {
            content.setStrokingColor(GREY)
            content.setLineWidth(width)
            content.moveTo(LEFT, y)
            content.lineTo(RIGHT, y)
            content.stroke()
        }

        private fun fill(x: Float, y: Float, width: Float, height: Float, color: Color) {
            content.setNonStrokingColor(color)
            content.addRect(x, y, width, height)
            content.fill()
        }

        private fun money(amount: Long): String = NumberFormat.getIntegerInstance(Locale.US).format(amount) + texts.currency

        private fun time(value: ZonedDateTime?): String = value?.format(TIME)?.let(texts::japanTime) ?: "-"

        override fun close() {
            if (this::content.isInitialized) content.close()
        }
    }

    private companion object {
        val HEIGHT = PDRectangle.A4.height
        const val LEFT = 48f
        val RIGHT = PDRectangle.A4.width - LEFT
        val WIDTH = RIGHT - LEFT
        val PRICE = RIGHT - 130
        val QUANTITY = RIGHT - 84
        const val BOTTOM = 92f
        const val LEADING = 15f
        val RED = Color(0xB0, 0x1E, 0x1E)
        val GREY = Color(0x55, 0x55, 0x55)
        val TIME: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")
    }
}
