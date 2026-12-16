package com.nagi4757.ec.api.auth.presentation.user

import com.nagi4757.ec.api.auth.application.CognitoMemberService
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.presentation.shared.AuthUserResponse
import com.nagi4757.ec.api.auth.presentation.shared.toAuthUserResponse
import com.nagi4757.ec.api.common.config.ApiErrorCodes
import com.nagi4757.ec.api.common.config.OpenApiConfig
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.security.JwtUserClaims
import com.nagi4757.ec.api.common.security.cognito.VerifiedCognitoToken
import io.swagger.v3.oas.annotations.Operation
import io.swagger.v3.oas.annotations.security.SecurityRequirement
import io.swagger.v3.oas.annotations.tags.Tag
import jakarta.validation.Valid
import jakarta.validation.constraints.NotBlank
import jakarta.validation.constraints.Size
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.security.core.annotation.AuthenticationPrincipal
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestAttribute
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestMapping
import org.springframework.web.bind.annotation.RestController

/**
 * The Cognito member's own account (ADR-002). Present only with Cognito on.
 * SecurityConfig lets only a verified Store-client Cognito token in (see
 * CognitoAccountAccess); the token is passed on as [VerifiedCognitoToken].
 */
@RestController
@RequestMapping("/api/user/auth")
@ConditionalOnProperty(prefix = "app.auth.cognito", name = ["enabled"], havingValue = "true")
@Tag(name = "User - Auth")
@SecurityRequirement(name = OpenApiConfig.BEARER_AUTH_NAME)
@ApiErrorCodes(ApiErrorCode.UNAUTHORIZED, ApiErrorCode.IDENTITY_PROVIDER_UNAVAILABLE)
class CognitoAccountController(
    private val cognitoMemberService: CognitoMemberService
) {
    data class RegistrationRequest(
        @field:NotBlank @field:Size(max = 100) val name: String
    )

    @PostMapping("/registration")
    @Operation(
        summary = "Register the signed-in Cognito user as a member",
        description = "The email address is read from Cognito and must be verified. 201 for a new member; " +
            "200 with the member already registered for this identity."
    )
    @ApiErrorCodes(
        ApiErrorCode.VALIDATION_FAILED,
        ApiErrorCode.MALFORMED_REQUEST,
        ApiErrorCode.EMAIL_NOT_VERIFIED,
        ApiErrorCode.EMAIL_ALREADY_EXISTS
    )
    fun register(
        @RequestAttribute(VerifiedCognitoToken.ATTRIBUTE) token: VerifiedCognitoToken,
        @Valid @RequestBody req: RegistrationRequest
    ): ResponseEntity<AuthUserResponse> {
        val registration = cognitoMemberService.register(token, req.name.trim())
        // A Store token never grants more than USER.
        val body = registration.user.toAuthUserResponse(role = registration.user.role.atMost(UserRole.USER))
        return ResponseEntity.status(if (registration.created) HttpStatus.CREATED else HttpStatus.OK).body(body)
    }

    @PostMapping("/email-sync")
    @Operation(
        summary = "Copy the verified email address from Cognito",
        description = "Called after the user verified a new address in Cognito. The member ID and orders do not change."
    )
    @ApiErrorCodes(ApiErrorCode.EMAIL_NOT_VERIFIED, ApiErrorCode.EMAIL_ALREADY_EXISTS, ApiErrorCode.IDENTITY_NOT_LINKED)
    fun syncEmail(
        @RequestAttribute(VerifiedCognitoToken.ATTRIBUTE) token: VerifiedCognitoToken,
        @AuthenticationPrincipal principal: JwtUserClaims
    ): AuthUserResponse {
        val user = cognitoMemberService.syncEmail(token, principal.userId)
        return user.toAuthUserResponse(role = user.role.atMost(UserRole.fromGranted(principal.role)))
    }
}
