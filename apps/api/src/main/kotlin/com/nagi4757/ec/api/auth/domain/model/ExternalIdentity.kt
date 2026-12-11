package com.nagi4757.ec.api.auth.domain.model

/**
 * A sign-in identity at an external OpenID Connect provider: the provider's
 * issuer and its user ID there (the token's `sub`).
 *
 * The pair, not the email address, identifies the person: `sub` never changes
 * and is never reused, while an email address can be changed by its owner and
 * registered by someone else.
 */
data class ExternalIdentity(
    val issuer: String,
    val subject: String
) {
    init {
        require(issuer.isNotBlank() && issuer.length <= MAX_LENGTH && issuer.all(::isVisibleAscii)) {
            "issuer must be 1-$MAX_LENGTH visible ASCII characters"
        }
        require(subject.isNotBlank() && subject.length <= MAX_LENGTH && subject.all(::isVisibleAscii)) {
            "subject must be 1-$MAX_LENGTH visible ASCII characters"
        }
    }

    private companion object {
        /** OpenID Connect Core 1.0, 2: sub "MUST NOT exceed 255 ASCII characters". */
        const val MAX_LENGTH = 255

        fun isVisibleAscii(c: Char): Boolean = c in '!'..'~'
    }
}

/** The internal user an [ExternalIdentity] is linked to, as the database holds it now. */
data class LinkedUser(
    val userId: Long,
    val email: String,
    val role: UserRole
)
