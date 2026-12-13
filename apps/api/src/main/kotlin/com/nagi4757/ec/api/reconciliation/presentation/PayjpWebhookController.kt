package com.nagi4757.ec.api.reconciliation.presentation

import com.nagi4757.ec.api.common.error.PayloadTooLargeException
import com.nagi4757.ec.api.reconciliation.application.PayjpWebhookReceiver
import io.swagger.v3.oas.annotations.Hidden
import jakarta.servlet.http.HttpServletRequest
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.http.CacheControl
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RestController

/**
 * `POST /api/webhooks/payjp` (ADR-004 B5). Called by PAY.JP, not by a browser, so it
 * takes no JWT; the PAY.JP webhook token authenticates it. Hidden from the API
 * document, which describes the endpoints of our own clients.
 *
 * The order matters: the token first, then the size, then the body. A 2xx is sent
 * only after the event is committed to the inbox.
 */
@Hidden
@RestController
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
class PayjpWebhookController(
    private val receiver: PayjpWebhookReceiver
) {
    @PostMapping(PATH)
    fun receive(request: HttpServletRequest): ResponseEntity<Void> {
        receiver.authenticate(request.getHeader(TOKEN_HEADER))
        receiver.receive(readBounded(request))
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).build()
    }

    /** At most [MAX_BODY_BYTES]; a larger body is refused before it is parsed. */
    private fun readBounded(request: HttpServletRequest): ByteArray {
        if (request.contentLengthLong > MAX_BODY_BYTES) throw PayloadTooLargeException()
        val body = request.inputStream.readNBytes(MAX_BODY_BYTES + 1)
        if (body.size > MAX_BODY_BYTES) throw PayloadTooLargeException()
        return body
    }

    companion object {
        const val PATH = "/api/webhooks/payjp"
        const val TOKEN_HEADER = "X-Payjp-Webhook-Token"

        /** A payment flow event is a few kilobytes; this leaves room without inviting large bodies. */
        const val MAX_BODY_BYTES = 64 * 1024
    }
}
