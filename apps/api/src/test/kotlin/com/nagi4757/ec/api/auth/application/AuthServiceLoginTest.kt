package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.application.command.LoginCommand
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.InvalidCredentialsException
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.mockito.Mockito.mock
import org.mockito.Mockito.`when`
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder
import kotlin.test.assertEquals

/** The legacy sign-in with members that have no password here (V15). */
class AuthServiceLoginTest {
    private val users = mock(UserRepository::class.java)
    private val encoder = BCryptPasswordEncoder(4)
    private val service = AuthService(
        users,
        encoder,
        JwtTokenProvider("test-only-dummy-jwt-secret-at-least-32-bytes-long", 3600)
    )

    @Test
    fun `a Cognito-only member cannot sign in with a password, whatever is sent`() {
        `when`(users.findByEmail("member@example.test")).thenReturn(
            User(id = 7L, email = "member@example.test", passwordHash = null, name = "Member", role = UserRole.USER)
        )

        listOf("", "x", "any password at all").forEach { password ->
            assertThrows<InvalidCredentialsException> { service.login(LoginCommand("member@example.test", password)) }
        }
    }

    @Test
    fun `a legacy member with a BCrypt hash still signs in`() {
        `when`(users.findByEmail("legacy@example.test")).thenReturn(
            User(id = 8L, email = "legacy@example.test", passwordHash = encoder.encode("correct horse"), name = "Legacy", role = UserRole.USER)
        )

        assertEquals(8L, service.login(LoginCommand("legacy@example.test", "correct horse")).user.id)
        assertThrows<InvalidCredentialsException> { service.login(LoginCommand("legacy@example.test", "wrong")) }
    }
}
