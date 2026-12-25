package com.nagi4757.ec.api.receipt.infra.pdf

import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage

/** The words of a receipt. Changing one needs a new layout version in ReceiptKey. */
internal class ReceiptTexts private constructor(
    val title: String,
    val notice: String,
    val noticeDetail: String,
    val footer: String,
    val amountLabel: String,
    val orderedAt: String,
    val paidAt: String,
    val method: String,
    val demoPayment: String,
    val refunded: String,
    val item: String,
    val price: String,
    val quantity: String,
    val lineAmount: String,
    val total: String,
    val currency: String,
    private val orderNumberFormat: String,
    private val addresseeFormat: String,
    private val refundAmountFormat: String,
    private val refundedAtFormat: String,
    private val keptFormat: String,
    private val timeFormat: String
) {
    fun orderNumber(id: Long): String = orderNumberFormat.format(id)
    fun addressee(name: String): String = addresseeFormat.format(name)
    fun refundAmount(amount: String): String = refundAmountFormat.format(amount)
    fun refundedAt(time: String): String = refundedAtFormat.format(time)
    fun kept(amount: String): String = keptFormat.format(amount)
    fun japanTime(time: String): String = timeFormat.format(time)

    companion object {
        fun of(language: ReceiptLanguage): ReceiptTexts = when (language) {
            ReceiptLanguage.JA -> JAPANESE
            ReceiptLanguage.KO -> KOREAN
        }

        private val JAPANESE = ReceiptTexts(
            title = "領収書（見本）",
            notice = "ポートフォリオのデモサイトが作った見本です。実際の決済は行われていません。",
            noticeDetail = "領収の証明、税務や経費の書類には使えません。",
            footer = "この見本は作成した時点の内容です。最新の状態は注文詳細で確認してください。事業者の情報と登録番号はありません。",
            amountLabel = "金額",
            orderedAt = "注文日時",
            paidAt = "決済日時",
            method = "決済方法",
            demoPayment = "デモ決済（実際の決済なし）",
            refunded = "返金済み",
            item = "商品名",
            price = "単価",
            quantity = "数量",
            lineAmount = "小計",
            total = "合計",
            currency = "円",
            orderNumberFormat = "注文番号 #%d",
            addresseeFormat = "%s 様",
            refundAmountFormat = "返金額 %s",
            refundedAtFormat = "返金日時 %s",
            keptFormat = "差引 %s",
            timeFormat = "%s（日本時間）"
        )

        private val KOREAN = ReceiptTexts(
            title = "영수증(견본)",
            notice = "포트폴리오 데모 사이트가 만든 견본입니다. 실제 결제는 이루어지지 않았습니다.",
            noticeDetail = "영수 증명이나 세무, 경비 서류로 사용할 수 없습니다.",
            footer = "이 견본은 만든 시점의 내용입니다. 최신 상태는 주문 상세에서 확인해 주세요. 사업자 정보와 등록 번호는 없습니다.",
            amountLabel = "금액",
            orderedAt = "주문 일시",
            paidAt = "결제 일시",
            method = "결제 방법",
            demoPayment = "데모 결제(실제 결제 없음)",
            refunded = "환불 완료",
            item = "상품명",
            price = "단가",
            quantity = "수량",
            lineAmount = "소계",
            total = "합계",
            currency = "엔",
            orderNumberFormat = "주문 번호 #%d",
            addresseeFormat = "%s 님",
            refundAmountFormat = "환불 금액 %s",
            refundedAtFormat = "환불 일시 %s",
            keptFormat = "차감 후 %s",
            timeFormat = "%s(일본 시간)"
        )
    }
}
