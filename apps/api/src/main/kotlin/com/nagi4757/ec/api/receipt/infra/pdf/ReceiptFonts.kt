package com.nagi4757.ec.api.receipt.infra.pdf

import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage
import org.apache.fontbox.ttf.TTFParser
import org.apache.fontbox.ttf.TrueTypeFont
import org.apache.pdfbox.io.RandomAccessReadBuffer
import org.apache.pdfbox.pdmodel.PDDocument
import org.apache.pdfbox.pdmodel.PDPageContentStream
import org.apache.pdfbox.pdmodel.font.PDType0Font
import org.apache.pdfbox.util.Matrix
import java.text.Normalizer

/**
 * The two embedded fonts of a receipt: BIZ UDPGothic holds every kanji of JIS X 0208
 * but no Hangul, NanumGothic every Hangul syllable but no kanji. The language's own
 * font comes first and the other one supplies what it lacks, so a Korean name on a
 * Japanese receipt, or the reverse, prints. A character neither holds prints as 〓.
 *
 * Only the glyphs used are written to the PDF. A font is read when it is first needed
 * and released with the receipt; nothing is kept in memory between receipts.
 */
class ReceiptFonts(private val document: PDDocument, language: ReceiptLanguage) : AutoCloseable {
    private class Face(document: PDDocument, resource: String) : AutoCloseable {
        private val ttf: TrueTypeFont = TTFParser().parse(
            RandomAccessReadBuffer(requireNotNull(ReceiptFonts::class.java.getResourceAsStream(resource)) { "$resource is missing" })
        )
        private val characters = ttf.unicodeCmapLookup
        val font: PDType0Font = PDType0Font.load(document, ttf, true)

        fun has(codePoint: Int): Boolean = characters.getGlyphId(codePoint) != 0

        override fun close() = ttf.close()
    }

    private val opened = mutableListOf<Face>()
    private val japanese by lazy { open("/fonts/BIZUDPGothic-Regular.ttf") }
    private val korean by lazy { open("/fonts/NanumGothic-Regular.ttf") }
    private val order: List<Lazy<Face>> =
        listOf(lazy { japanese }, lazy { korean }).let { if (language == ReceiptLanguage.KO) it.reversed() else it }

    private fun open(resource: String): Face = Face(document, resource).also(opened::add)

    private data class Run(val face: Face, val text: String)

    fun width(text: String, size: Float): Float =
        runs(text).sumOf { it.face.font.getStringWidth(it.text).toDouble() }.toFloat() / 1000f * size

    fun show(content: PDPageContentStream, text: String, size: Float, at: Matrix) {
        content.beginText()
        content.setTextMatrix(at)
        runs(text).forEach { run ->
            content.setFont(run.face.font, size)
            content.showText(run.text)
        }
        content.endText()
    }

    /** [text] in lines no wider than [width]; Japanese and Korean may break between any two characters. */
    fun wrap(text: String, size: Float, width: Float): List<String> {
        val lines = mutableListOf(StringBuilder())
        clean(text).codePoints().forEach { codePoint ->
            val character = Character.toString(codePoint)
            val line = lines.last()
            if (line.isNotEmpty() && width(line.toString() + character, size) > width) {
                lines += StringBuilder(character)
            } else {
                line.append(character)
            }
        }
        return lines.map { it.toString().trim() }
    }

    private fun runs(text: String): List<Run> {
        val runs = mutableListOf<Pair<Face, StringBuilder>>()
        clean(text).codePoints().forEach { codePoint ->
            val face = order.firstOrNull { it.value.has(codePoint) }?.value
            val (used, character) = if (face != null) face to Character.toString(codePoint) else japanese to MISSING
            if (runs.lastOrNull()?.first !== used) runs += used to StringBuilder()
            runs.last().second.append(character)
        }
        return runs.map { (face, characters) -> Run(face, characters.toString()) }
    }

    /** Composed characters (か + ゛ as one), and no control or invisible formatting character. */
    private fun clean(text: String): String =
        Normalizer.normalize(text, Normalizer.Form.NFC)
            .replace(Regex("\\s+"), " ")
            .replace(Regex("[\\p{Cc}\\p{Cf}\\x{FE00}-\\x{FE0F}]"), "")

    override fun close() = opened.forEach(Face::close)

    private companion object {
        const val MISSING = "〓"
    }
}
