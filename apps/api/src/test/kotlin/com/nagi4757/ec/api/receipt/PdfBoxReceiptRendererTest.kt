package com.nagi4757.ec.api.receipt

import com.nagi4757.ec.api.receipt.domain.model.Receipt
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLine
import com.nagi4757.ec.api.receipt.domain.model.ReceiptRefund
import com.nagi4757.ec.api.receipt.infra.pdf.PdfBoxReceiptRenderer
import org.apache.pdfbox.Loader
import org.apache.pdfbox.pdmodel.PDDocument
import org.apache.pdfbox.pdmodel.font.PDType0Font
import org.apache.pdfbox.text.PDFTextStripper
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.EnumSource
import java.time.ZoneId
import java.time.ZonedDateTime

/** Reads the PDFs back: what a viewer finds in them, page by page, and the fonts they carry. */
class PdfBoxReceiptRendererTest {
    private val renderer = PdfBoxReceiptRenderer()
    private val paidAt = ZonedDateTime.of(2026, 12, 24, 0, 30, 0, 0, ZoneId.of("Asia/Tokyo"))

    private fun receipt(name: String = "髙橋 花子", lines: List<ReceiptLine> = listOf(line("ワイヤレスイヤホン")), refund: ReceiptRefund? = null) =
        Receipt(42, name, paidAt.minusMinutes(1), paidAt, lines, lines.sumOf { it.lineAmount }, refund)

    private fun line(name: String, price: Long = 12_800, quantity: Int = 2) = ReceiptLine(name, price, quantity, price * quantity)

    private fun <T> read(pdf: ByteArray, block: (PDDocument) -> T): T = Loader.loadPDF(pdf).use(block)

    private fun pages(pdf: ByteArray): List<String> = read(pdf) { document ->
        (1..document.numberOfPages).map { page ->
            PDFTextStripper().apply { startPage = page; endPage = page; sortByPosition = true }.getText(document)
        }
    }

    /** DEMO per page in drawing order: the mark across the page and the one in the band. */
    private fun demoMarks(pdf: ByteArray): List<Int> = read(pdf) { document ->
        (1..document.numberOfPages).map { page ->
            val drawn = PDFTextStripper().apply { startPage = page; endPage = page }.getText(document).replace(Regex("\\s"), "")
            Regex("DEMO").findAll(drawn).count()
        }
    }

    @Test
    fun `a Japanese receipt prints the order, the times in Japan and the amounts`() {
        val text = pages(renderer.render(receipt(), ReceiptLanguage.JA)).single()

        assertThat(text).contains(
            "領収書（見本）", "注文番号 #42", "髙橋 花子 様", "25,600円", "2026-12-24 00:30（日本時間）", "ワイヤレスイヤホン", "12,800円", "デモ決済（実際の決済なし）"
        )
        assertThat(text).doesNotContain("返金済み").doesNotContain("〓")
    }

    @Test
    fun `a Korean receipt prints in Korean, with Japanese product names`() {
        val text = pages(renderer.render(receipt(name = "홍길동"), ReceiptLanguage.KO)).single()

        assertThat(text).contains("영수증(견본)", "홍길동 님", "25,600엔", "데모 결제(실제 결제 없음)", "ワイヤレスイヤホン").doesNotContain("〓")
    }

    @ParameterizedTest
    @EnumSource(ReceiptLanguage::class)
    fun `names of the other language, rare kanji and characters no font holds never fail`(language: ReceiptLanguage) {
        val name = "김 똠방각하 𠮷野家 齋藤 か\u3099 🎧\u200b\n改行"
        val text = pages(renderer.render(receipt(name = name, lines = listOf(line("鬱 갂 ☕️ Ünïcode ﾊﾝｶｸ"))), language)).single()

        assertThat(text).contains("똠방각하", "野家", "齋藤", "が", "改行", "鬱", "갂", "ﾊﾝｶｸ")
        // Outside both fonts: marked, not dropped.
        assertThat(text).contains("〓")
    }

    @Test
    fun `a refunded order says so with the date, the amount and nothing kept`() {
        val refunded = receipt(refund = ReceiptRefund(paidAt.plusDays(1), 25_600))

        assertThat(pages(renderer.render(refunded, ReceiptLanguage.JA)).single())
            .contains("返金済み", "返金額 25,600円", "返金日時 2026-12-25 00:30（日本時間）", "差引 0円")
        assertThat(pages(renderer.render(refunded, ReceiptLanguage.KO)).single()).contains("환불 완료", "환불 금액 25,600엔", "차감 후 0엔")
    }

    @ParameterizedTest
    @EnumSource(ReceiptLanguage::class)
    fun `every page of a long receipt carries the DEMO marks and the notice, and no line is lost`(language: ReceiptLanguage) {
        val lines = (1..60).map { line("商品 $it " + "とても長い商品名".repeat(it % 5)) }

        val pages = pages(renderer.render(receipt(lines = lines), language))

        assertThat(pages.size).isGreaterThan(1)
        val notice = if (language == ReceiptLanguage.JA) "実際の決済は行われていません" else "실제 결제는 이루어지지 않았습니다"
        assertThat(pages).allSatisfy { page ->
            assertThat(page).contains(notice)
        }
        assertThat(demoMarks(renderer.render(receipt(lines = lines), language))).isEqualTo(List(pages.size) { 2 })
        (1..60).forEach { number -> assertThat(pages.joinToString("\n")).containsPattern("商品 $number\\b") }
    }

    @Test
    fun `the fonts are embedded as subsets, so the file is small and needs no font of the reader`() {
        val pdf = renderer.render(receipt(name = "홍길동"), ReceiptLanguage.JA)

        assertThat(pdf.size).isLessThan(120_000)
        read(pdf) { document ->
            val fonts = document.pages.flatMap { page -> page.resources.fontNames.map(page.resources::getFont) }
            assertThat(fonts).isNotEmpty().allSatisfy { font ->
                assertThat(font).isInstanceOf(PDType0Font::class.java)
                assertThat(font.isEmbedded).isTrue()
                assertThat(font.name).matches("[A-Z]{6}\\+.*")
            }
        }
    }

    @Test
    fun `no seller, address, email or registration number is printed`() {
        val text = pages(renderer.render(receipt(), ReceiptLanguage.JA)).single()

        assertThat(text).contains("事業者の情報と登録番号はありません").doesNotContainPattern("T\\d{13}").doesNotContain("@").doesNotContain("〒").doesNotContain("株式会社")
    }
}
