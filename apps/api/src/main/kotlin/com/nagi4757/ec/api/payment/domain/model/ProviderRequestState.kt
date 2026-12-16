package com.nagi4757.ec.api.payment.domain.model

/**
 * Whether a provider-side create may be sent (again), as stored on the row
 * (ADR-004). A send is claimed only from "never sent" or [RESENDABLE], so at most
 * one request is in flight, and nothing leaves [BLOCKED].
 */
enum class ProviderRequestState {
    /** A request owns the send, or ended without recording its answer. Not sent again. */
    SENT,

    /** The last answer allows the same key again: 502 / 503 / 504, network, idempotency_timeout. */
    RESENDABLE,

    /** The answer must not be replayed (500, idempotency_conflict). Resolved by lookup only. */
    BLOCKED
}
