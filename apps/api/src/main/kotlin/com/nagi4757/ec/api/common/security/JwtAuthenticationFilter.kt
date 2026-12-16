package com.nagi4757.ec.api.common.security

import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.security.cognito.CognitoAuthenticator
import jakarta.servlet.FilterChain
import jakarta.servlet.http.HttpServletRequest
import jakarta.servlet.http.HttpServletResponse
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken
import org.springframework.security.core.authority.SimpleGrantedAuthority
import org.springframework.security.core.context.SecurityContextHolder
import org.springframework.stereotype.Component
import org.springframework.web.filter.OncePerRequestFilter

/**
 * Authenticates the bearer token.
 *
 * Two separate paths (ADR-002): a token whose issuer is the configured Cognito
 * user pool goes only to [CognitoAuthenticator] (present when Cognito is
 * enabled); every other token goes only to the legacy HS256 path. A rejected
 * token leaves the request unauthenticated, so protected endpoints answer 401
 * and public ones still work.
 */
@Component
class JwtAuthenticationFilter(
    private val jwtTokenProvider: JwtTokenProvider,
    private val cognitoAuthenticator: CognitoAuthenticator?
) : OncePerRequestFilter() {
    override fun doFilterInternal(
        request: HttpServletRequest,
        response: HttpServletResponse,
        filterChain: FilterChain
    ) {
        val header = request.getHeader("Authorization")
        val token = header
            ?.takeIf { it.startsWith("Bearer ") }
            ?.removePrefix("Bearer ")
            ?.trim()

        if (!token.isNullOrBlank()) {
            val claims = if (cognitoAuthenticator?.isCognitoToken(token) == true) {
                authenticateCognito(cognitoAuthenticator, token, request)
            } else {
                jwtTokenProvider.parseAccessToken(token)
            }
            if (claims != null) {
                val authority = SimpleGrantedAuthority("ROLE_${claims.role}")
                val auth = UsernamePasswordAuthenticationToken(claims, null, listOf(authority))
                SecurityContextHolder.getContext().authentication = auth
            }
        }

        filterChain.doFilter(request, response)
    }

    private fun authenticateCognito(
        authenticator: CognitoAuthenticator,
        token: String,
        request: HttpServletRequest
    ): JwtUserClaims? =
        when (val result = authenticator.authenticate(token)) {
            is CognitoAuthenticator.Result.Authenticated -> result.principal
            CognitoAuthenticator.Result.NotLinked -> {
                AuthenticationFailure.record(request, ApiErrorCode.IDENTITY_NOT_LINKED)
                null
            }
            CognitoAuthenticator.Result.Rejected -> null
        }
}
