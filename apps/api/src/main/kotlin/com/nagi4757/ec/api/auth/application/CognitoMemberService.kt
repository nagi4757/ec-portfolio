package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ApplicationException
import com.nagi4757.ec.api.common.error.EmailAlreadyExistsException
import com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.common.security.cognito.CognitoUserInfoClient
import com.nagi4757.ec.api.common.security.cognito.VerifiedCognitoToken
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.stereotype.Service

/**
 * Member registration and the email address refresh for Cognito sign-in
 * (ADR-002, "Sign-up, account recovery and account settings").
 *
 * The email address always comes from Cognito's UserInfo endpoint, called with
 * the caller's own access token, and only when Cognito says it is verified and
 * names the same subject as the token. The frontend sends no address. No
 * password, verification code or reset code passes through here.
 *
 * The UserInfo call happens before any transaction, so no database lock is held
 * while waiting for Cognito.
 */
@Service
@ConditionalOnProperty(prefix = "app.auth.cognito", name = ["enabled"], havingValue = "true")
class CognitoMemberService(
    private val userInfoClient: CognitoUserInfoClient,
    private val userIdentityService: UserIdentityService,
    private val userRepository: UserRepository
) {
    data class Registration(val user: User, val created: Boolean)

    /**
     * Registers the identity of [token] as a new `USER` named [name].
     *
     * Repeating the call, also concurrently, returns the member already
     * registered for this identity (`created = false`), so a retry after a lost
     * response is safe. An address that belongs to another user is refused with
     * EMAIL_ALREADY_EXISTS and never linked: an existing account is linked only
     * through the administrator-controlled procedure.
     */
    fun register(token: VerifiedCognitoToken, name: String): Registration {
        existing(token)?.let { return it }
        val email = verifiedEmail(token)
        return try {
            Registration(userIdentityService.registerUser(email, name, token.identity), created = true)
        } catch (e: EmailAlreadyExistsException) {
            // A concurrent request for the same identity may have created it.
            existing(token) ?: throw e
        } catch (e: IdentityAlreadyLinkedException) {
            existing(token) ?: throw e
        }
    }

    /**
     * Copies the verified email address from Cognito to the linked user
     * [userId], after the user verified a new address there. The identity, the
     * user ID and the orders stay as they are.
     */
    fun syncEmail(token: VerifiedCognitoToken, userId: Long): User {
        val linked = userIdentityService.findLinkedUser(token.identity)
        if (linked == null || linked.userId != userId) {
            throw ApplicationException(ApiErrorCode.IDENTITY_NOT_LINKED)
        }
        return userIdentityService.updateEmail(userId, verifiedEmail(token))
    }

    private fun existing(token: VerifiedCognitoToken): Registration? =
        userIdentityService.findLinkedUser(token.identity)?.let { linked ->
            val user = userRepository.findById(linked.userId)
                ?: throw ResourceNotFoundException(ApiErrorCode.USER_NOT_FOUND)
            Registration(user, created = false)
        }

    private fun verifiedEmail(token: VerifiedCognitoToken): String {
        val info = userInfoClient.fetch(token)
        if (info.subject != token.identity.subject) {
            throw ApplicationException(ApiErrorCode.UNAUTHORIZED)
        }
        val email = info.email
        if (!info.emailVerified || email.isNullOrBlank() || email.length > MAX_EMAIL_LENGTH || !EMAIL.matches(email)) {
            throw ApplicationException(ApiErrorCode.EMAIL_NOT_VERIFIED)
        }
        return email
    }

    private companion object {
        const val MAX_EMAIL_LENGTH = 255

        /** A sanity check only: Cognito has verified the address by code. */
        val EMAIL = Regex("""[^\s@]+@[^\s@]+""")
    }
}
