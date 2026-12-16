package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.auth.application.UserIdentityService
import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.LinkedUser
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.common.security.JwtUserClaims
import com.nimbusds.jwt.JWTParser
import org.slf4j.LoggerFactory
import org.springframework.security.oauth2.jwt.Jwt
import org.springframework.security.oauth2.jwt.JwtClaimNames
import org.springframework.security.oauth2.jwt.JwtDecoder
import org.springframework.security.oauth2.jwt.JwtException
import org.springframework.security.oauth2.jwt.JwtValidationException

/**
 * Authenticates Cognito access tokens and maps them to internal users (ADR-002).
 *
 * Cognito authenticates; the database authorizes. The principal's user ID,
 * email address and role come from the linked `users` row, read on every
 * request, never from the token. `ADMIN` needs all three of: `users.role =
 * ADMIN`, membership of the Cognito `admin` group, and a token issued to the
 * Admin app client. Missing any of them, a linked user is a `USER`.
 */
class CognitoAuthenticator(
    private val properties: CognitoProperties,
    private val decoder: JwtDecoder,
    private val userIdentityService: UserIdentityService
) {
    sealed interface Result {
        class Authenticated(val principal: JwtUserClaims, val token: VerifiedCognitoToken) : Result

        /** A valid Cognito token whose identity is not linked to any user. */
        class NotLinked(val token: VerifiedCognitoToken) : Result

        /** Not a valid Cognito access token. Never retried as a legacy token. */
        data object Rejected : Result
    }

    /**
     * Whether the token names this pool as its issuer. The claim is read without
     * checking the signature: it only chooses the decoder. A token routed here is
     * decided here and never falls back to the legacy HS256 path.
     */
    fun isCognitoToken(token: String): Boolean =
        runCatching { JWTParser.parse(token).jwtClaimsSet.issuer }.getOrNull() == properties.issuer

    fun authenticate(token: String): Result {
        val jwt = try {
            decoder.decode(token)
        } catch (e: JwtException) {
            log.debug("Cognito access token rejected: {}", rejectionReason(e))
            return Result.Rejected
        }
        val identity = runCatching {
            ExternalIdentity(jwt.getClaimAsString(JwtClaimNames.ISS), jwt.subject)
        }.getOrElse {
            log.debug("Cognito access token rejected: the issuer or subject is not a valid identity")
            return Result.Rejected
        }
        val client = if (jwt.getClaimAsString(CognitoAccessTokenDecoder.CLIENT_ID_CLAIM) == properties.adminClientId) {
            CognitoClient.ADMIN
        } else {
            CognitoClient.STORE
        }
        val verified = VerifiedCognitoToken(identity, client, token)
        val user = userIdentityService.findLinkedUser(identity) ?: return Result.NotLinked(verified)
        return Result.Authenticated(
            JwtUserClaims(userId = user.userId, email = user.email, role = effectiveRole(user, jwt, client).name),
            verified
        )
    }

    private fun effectiveRole(user: LinkedUser, jwt: Jwt, client: CognitoClient): UserRole {
        val inAdminGroup = jwt.getClaimAsStringList(CognitoAccessTokenDecoder.GROUPS_CLAIM)
            .orEmpty()
            .contains(CognitoAccessTokenDecoder.ADMIN_GROUP)
        val viaAdminClient = client == CognitoClient.ADMIN
        return if (user.role == UserRole.ADMIN && inAdminGroup && viaAdminClient) UserRole.ADMIN else UserRole.USER
    }

    /**
     * The validators' own descriptions, or else only the exception type: a
     * parser's message can quote parts of the token, which is never logged.
     */
    private fun rejectionReason(e: JwtException): String =
        (e as? JwtValidationException)?.errors?.joinToString { it.description.orEmpty() } ?: e.javaClass.simpleName

    private companion object {
        val log = LoggerFactory.getLogger(CognitoAuthenticator::class.java)
    }
}
