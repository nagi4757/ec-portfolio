package com.nagi4757.ec.api.receipt.presentation.user

import com.nagi4757.ec.api.common.config.ApiErrorCodes
import com.nagi4757.ec.api.common.config.OpenApiConfig
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.security.JwtUserClaims
import com.nagi4757.ec.api.receipt.application.ReceiptService
import com.nagi4757.ec.api.receipt.domain.model.ReceiptLanguage
import io.swagger.v3.oas.annotations.Operation
import io.swagger.v3.oas.annotations.media.Schema
import io.swagger.v3.oas.annotations.security.SecurityRequirement
import io.swagger.v3.oas.annotations.tags.Tag
import jakarta.validation.Valid
import jakarta.validation.constraints.NotNull
import jakarta.validation.constraints.Pattern
import org.springframework.security.core.annotation.AuthenticationPrincipal
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RestController
import java.time.Instant

/** The receipt of the member's own order (#229). A POST: it may store a PDF, and it answers with a link that needs no sign-in. */
@RestController
@RequestMapping("/api/user/orders")
@Tag(name = "User - Orders")
@SecurityRequirement(name = OpenApiConfig.BEARER_AUTH_NAME)
@ApiErrorCodes(ApiErrorCode.UNAUTHORIZED)
class ReceiptUserController(
    private val receiptService: ReceiptService
) {
    data class ReceiptRequest(
        @field:NotNull
        @field:Pattern(regexp = "ja|ko")
        @field:Schema(description = "The language of the receipt.", allowableValues = ["ja", "ko"])
        val language: String?
    )

    data class ReceiptResponse(
        @field:Schema(description = "Downloads the PDF without a sign-in until it expires. Do not store or share it.")
        val url: String,
        val expiresAt: Instant
    ) {
        /** Never prints the link. */
        override fun toString(): String = "ReceiptResponse(expiresAt=$expiresAt)"
    }

    @PostMapping("/{id}/receipt")
    @Operation(
        summary = "Get a download link to an order's receipt",
        description = "A demo receipt as a PDF, for a paid order or one cancelled by a completed refund. " +
            "The link works for 5 minutes; repeating the request is safe."
    )
    @ApiErrorCodes(
        ApiErrorCode.VALIDATION_FAILED,
        ApiErrorCode.ORDER_NOT_FOUND,
        ApiErrorCode.RECEIPT_NOT_AVAILABLE,
        ApiErrorCode.RECEIPT_TEMPORARILY_UNAVAILABLE
    )
    fun issueReceipt(
        @AuthenticationPrincipal principal: JwtUserClaims,
        @PathVariable id: Long,
        @Valid @RequestBody req: ReceiptRequest
    ): ReceiptResponse {
        val language = requireNotNull(ReceiptLanguage.fromCode(requireNotNull(req.language)))
        val link = receiptService.issue(principal.userId, id, language)
        return ReceiptResponse(link.url, link.expiresAt)
    }
}
