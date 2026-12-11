package com.nagi4757.ec.api.common.security.cognito

import org.springframework.security.authorization.AuthorityAuthorizationManager
import org.springframework.security.authorization.AuthorizationDecision
import org.springframework.security.authorization.AuthorizationManager
import org.springframework.security.authorization.AuthorizationManagers
import org.springframework.security.web.access.intercept.RequestAuthorizationContext

/**
 * Who may call the Cognito account endpoints (ADR-002).
 *
 * - Registration: a verified Store-client Cognito token, linked or not. This is
 *   the only endpoint an unlinked identity reaches; everywhere else it stays
 *   unauthenticated (401 IDENTITY_NOT_LINKED).
 * - Email refresh: a verified Store-client Cognito token of a linked user.
 *
 * Legacy tokens, Admin-client tokens and requests without a token are refused.
 * With Cognito off no request carries a verified token, so both are refused.
 */
object CognitoAccountAccess {
    const val REGISTRATION_PATH = "/api/user/auth/registration"
    const val EMAIL_SYNC_PATH = "/api/user/auth/email-sync"

    fun registration(): AuthorizationManager<RequestAuthorizationContext> = storeToken

    fun emailSync(): AuthorizationManager<RequestAuthorizationContext> =
        AuthorizationManagers.allOf(AuthorityAuthorizationManager.hasAnyRole("USER", "ADMIN"), storeToken)

    private val storeToken = AuthorizationManager<RequestAuthorizationContext> { _, context ->
        AuthorizationDecision(VerifiedCognitoToken.of(context.request)?.client == CognitoClient.STORE)
    }
}
