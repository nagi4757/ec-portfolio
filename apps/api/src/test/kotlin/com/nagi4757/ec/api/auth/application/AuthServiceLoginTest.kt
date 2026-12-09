package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.application.command.LoginCommand
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.InvalidCredentialsException
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.common.security.LegacyAdminAccess
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.mockito.Mockito.mock
import org.mockito.Mockito.`when`
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder
import kotlin.test.assertEquals

/** The legacy sign-in with members that have no password here (V15), and with legacy ADMIN off. */
class AuthServiceLoginTest {
    private val users = mock(UserRepository::class.java)
    private val encoder = BCryptPasswordEncoder(4)
    private val service = service(legacyAdminEnabled = true)

    private fun service(legacyAdminEnabled: Boolean) = AuthService(
        users,
        encoder,
        JwtTokenProvider("test-only-dummy-jwt-secret-at-least-32-bytes-long", 3600),
        LegacyAdminAccess(enabled = legacyAdminEnabled, cognitoEnabled = true)
    )

    private fun member(id: Long, role: UserRole) = User(
        id = id, email = "m$id@example.test", passwordHash = encoder.encode("correct horse"), name = "M", role = role
    ).also { `when`(users.findByEmail(it.email)).thenReturn(it) }

    @Test
    fun `with legacy ADMIN on, an administrator still signs in as before`() {
        val admin = member(9L, UserRole.ADMIN)

        assertEquals(UserRole.ADMIN, service.login(LoginCommand(admin.email, "correct horse")).user.role)
    }

    @Test
    fun `with legacy ADMIN off, an administrator is refused like a wrong password and a member still signs in`() {
        val off = service(legacyAdminEnabled = false)
        val admin = member(10L, UserRole.ADMIN)
        val user = member(11L, UserRole.USER)

        assertThrows<InvalidCredentialsException> { off.login(LoginCommand(admin.email, "correct horse")) }
        assertThrows<InvalidCredentialsException> { off.login(LoginCommand(admin.email, "wrong")) }
        assertEquals(11L, off.login(LoginCommand(user.email, "correct horse")).user.id)
    }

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
