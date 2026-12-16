package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.application.command.LoginCommand
import com.nagi4757.ec.api.auth.application.command.SignUpCommand
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.InvalidCredentialsException
import com.nagi4757.ec.api.common.error.SignUpClosedException
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.common.security.LegacyAdminAccess
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.mockito.ArgumentCaptor
import org.mockito.ArgumentMatchers.eq
import org.mockito.Mockito.clearInvocations
import org.mockito.Mockito.mock
import org.mockito.Mockito.spy
import org.mockito.Mockito.times
import org.mockito.Mockito.verify
import org.mockito.Mockito.verifyNoInteractions
import org.mockito.Mockito.`when`
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * The legacy sign-in and sign-up: members that have no password here (V15),
 * legacy ADMIN off, and answers that do not tell whether an address is
 * registered (#146).
 */
class AuthServiceLoginTest {
    private val users = mock(UserRepository::class.java)
    private val encoder = spy(BCryptPasswordEncoder(4))
    private val service = service(legacyAdminEnabled = true)

    private fun service(legacyAdminEnabled: Boolean, signUpEnabled: Boolean = true) = AuthService(
        users,
        encoder,
        JwtTokenProvider("test-only-dummy-jwt-secret-at-least-32-bytes-long", 3600),
        LegacyAdminAccess(enabled = legacyAdminEnabled, cognitoEnabled = true),
        signUpEnabled
    )

    @Test
    fun `every sign-in runs exactly one BCrypt verification at the encoder's cost, registered or not`() {
        member(20L, UserRole.USER)
        member(21L, UserRole.ADMIN)
        `when`(users.findByEmail("cognito@example.test")).thenReturn(
            User(id = 22L, email = "cognito@example.test", passwordHash = null, name = "C", role = UserRole.USER)
        )
        val adminOff = service(legacyAdminEnabled = false)
        val attempts = listOf(
            service to LoginCommand("unknown@example.test", "correct horse"),
            service to LoginCommand("cognito@example.test", "correct horse"),
            service to LoginCommand("m20@example.test", "wrong"),
            service to LoginCommand("m20@example.test", "correct horse"),
            adminOff to LoginCommand("m21@example.test", "correct horse")
        )

        attempts.forEach { (service, command) ->
            clearInvocations(encoder)
            runCatching { service.login(command) }
            val hash = ArgumentCaptor.forClass(String::class.java)
            verify(encoder, times(1)).matches(eq(command.password), hash.capture())
            assertTrue(hash.value.startsWith("\$2a\$04\$"), "verified against a hash of another cost: ${hash.value}")
        }
    }

    @Test
    fun `an unknown address, a member without a password and a wrong password get the same refusal`() {
        member(30L, UserRole.USER)
        `when`(users.findByEmail("cognito@example.test")).thenReturn(
            User(id = 31L, email = "cognito@example.test", passwordHash = null, name = "C", role = UserRole.USER)
        )

        listOf("unknown@example.test" to "correct horse", "cognito@example.test" to "correct horse", "m30@example.test" to "wrong")
            .forEach { (email, password) ->
                assertThrows<InvalidCredentialsException> { service.login(LoginCommand(email, password)) }
            }
    }

    @Test
    fun `closed sign-up answers the same for a registered and a new address, without looking either up`() {
        member(40L, UserRole.USER)
        val closed = service(legacyAdminEnabled = true, signUpEnabled = false)
        clearInvocations(users)

        listOf("m40@example.test", "new@example.test").forEach { email ->
            assertThrows<SignUpClosedException> { closed.signUp(SignUpCommand(email, "correct horse", "New")) }
        }
        verifyNoInteractions(users)
    }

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
        val legacy = User(
            id = 8L, email = "legacy@example.test", passwordHash = encoder.encode("correct horse"), name = "Legacy", role = UserRole.USER
        )
        `when`(users.findByEmail("legacy@example.test")).thenReturn(legacy)

        assertEquals(8L, service.login(LoginCommand("legacy@example.test", "correct horse")).user.id)
        assertThrows<InvalidCredentialsException> { service.login(LoginCommand("legacy@example.test", "wrong")) }
    }
}
