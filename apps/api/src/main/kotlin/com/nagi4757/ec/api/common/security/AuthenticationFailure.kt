package com.nagi4757.ec.api.common.security

import com.nagi4757.ec.api.common.error.ApiErrorCode
import jakarta.servlet.http.HttpServletRequest

/**
 * Why a bearer token did not authenticate, when the reason is worth telling the
 * client. The filter records it; the entry point uses it only if the endpoint
 * needed authentication, so public endpoints keep working.
 */
object AuthenticationFailure {
    private val ATTRIBUTE = AuthenticationFailure::class.java.name

    fun record(request: HttpServletRequest, errorCode: ApiErrorCode) {
        request.setAttribute(ATTRIBUTE, errorCode)
    }

    fun of(request: HttpServletRequest): ApiErrorCode =
        request.getAttribute(ATTRIBUTE) as? ApiErrorCode ?: ApiErrorCode.UNAUTHORIZED
}
