package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import jakarta.servlet.http.HttpServletRequest

/** The app client a Cognito token was issued to. */
enum class CognitoClient { STORE, ADMIN }

/**
 * A Cognito access token that passed every check of [CognitoAccessTokenDecoder],
 * linked to a user or not. The authentication filter keeps it on the request,
 * for this request only, so that the endpoints that act on the Cognito account
 * (registration, email refresh) can call Cognito's UserInfo endpoint with the
 * same token. It never goes into the security context: an unlinked identity
 * stays unauthenticated everywhere else.
 */
class VerifiedCognitoToken(
    val identity: ExternalIdentity,
    val client: CognitoClient,
    val tokenValue: String
) {
    /** Never prints the token. */
    override fun toString(): String = "VerifiedCognitoToken(issuer=${identity.issuer}, client=$client)"

    companion object {
        const val ATTRIBUTE = "com.nagi4757.ec.api.common.security.cognito.VerifiedCognitoToken"

        fun of(request: HttpServletRequest): VerifiedCognitoToken? = request.getAttribute(ATTRIBUTE) as? VerifiedCognitoToken

        fun record(request: HttpServletRequest, token: VerifiedCognitoToken) = request.setAttribute(ATTRIBUTE, token)
    }
}
