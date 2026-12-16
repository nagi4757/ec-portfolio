package com.nagi4757.ec.api.common.security

import com.nagi4757.ec.api.auth.domain.model.UserRole
import org.springframework.beans.factory.annotation.Value
import org.springframework.stereotype.Component

/**
 * Whether the legacy HS256 path may still act as `ADMIN` (ADR-002, "Legacy
 * `ADMIN` during the transition").
 *
 * On by default, so nothing changes until it is turned off. Turned off
 * (`app.auth.legacy.admin-enabled=false`) once the Admin frontend signs in
 * through Cognito: the legacy sign-in then refuses an administrator, and a
 * legacy `ADMIN` token, already issued or not, authenticates nothing. Legacy
 * `USER` sign-in and tokens are not affected.
 *
 * Turning it off needs Cognito on (`app.auth.cognito.enabled=true`): with
 * both off no administrator could sign in at all, so the API refuses to start
 * rather than run that way. A value that is not a boolean also stops the
 * start-up.
 */
@Component
class LegacyAdminAccess(
    @Value("\${app.auth.legacy.admin-enabled:true}") val enabled: Boolean,
    @Value("\${app.auth.cognito.enabled:false}") cognitoEnabled: Boolean
) {
    init {
        check(enabled || cognitoEnabled) {
            "app.auth.legacy.admin-enabled=false needs app.auth.cognito.enabled=true: " +
                "otherwise no administrator can sign in"
        }
    }

    /** Whether a legacy sign-in or token with [role] may be used. */
    fun allows(role: String): Boolean = enabled || role != UserRole.ADMIN.name
}
