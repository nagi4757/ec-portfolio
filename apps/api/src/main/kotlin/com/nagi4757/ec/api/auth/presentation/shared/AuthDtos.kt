package com.nagi4757.ec.api.auth.presentation.shared

import com.nagi4757.ec.api.auth.application.dto.AuthResult
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import io.swagger.v3.oas.annotations.media.Schema
import jakarta.validation.constraints.Email
import jakarta.validation.constraints.NotBlank
import jakarta.validation.constraints.Size

object AuthRequest {
    data class SignUp(
        @field:Email @field:NotBlank val email: String,
        @field:Size(min = 8, max = 100) val password: String,
        @field:NotBlank @field:Size(max = 100) val name: String
    )

    data class Login(
        @field:Email @field:NotBlank val email: String,
        @field:NotBlank val password: String
    )
}

data class AuthUserResponse(
    val id: Long,
    val email: String,
    val name: String,
    @field:Schema(
        implementation = UserRole::class,
        description = "The role the request may act with: the stored role, lowered to what the sign-in grants " +
            "(with Cognito, ADMIN only for the Admin app client and the admin group). For display only: " +
            "the API checks the role on every request."
    )
    val role: String
)

data class AuthResponse(
    val accessToken: String,
    val tokenType: String,
    val user: AuthUserResponse
)

fun User.toAuthUserResponse(role: UserRole = this.role) = AuthUserResponse(
    id = requireNotNull(id),
    email = email,
    name = name,
    role = role.name
)

fun AuthResult.toResponse() = AuthResponse(
    accessToken = accessToken,
    tokenType = "Bearer",
    user = user.toAuthUserResponse()
)
