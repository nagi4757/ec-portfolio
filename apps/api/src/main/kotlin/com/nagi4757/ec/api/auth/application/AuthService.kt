package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.application.command.LoginCommand
import com.nagi4757.ec.api.auth.application.command.SignUpCommand
import com.nagi4757.ec.api.auth.application.dto.AuthResult
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.common.security.LegacyAdminAccess
import com.nagi4757.ec.api.common.error.EmailAlreadyExistsException
import com.nagi4757.ec.api.common.error.InvalidCredentialsException
import com.nagi4757.ec.api.common.error.SignUpClosedException
import com.nagi4757.ec.api.common.error.UserCreationFailedException
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.annotation.Value
import org.springframework.dao.DuplicateKeyException
import org.springframework.security.crypto.password.PasswordEncoder
import org.springframework.stereotype.Service
import org.springframework.transaction.annotation.Transactional
import java.util.UUID

@Service
class AuthService(
    private val userRepository: UserRepository,
    private val passwordEncoder: PasswordEncoder,
    private val jwtTokenProvider: JwtTokenProvider,
    private val legacyAdminAccess: LegacyAdminAccess,
    @Value("\${app.auth.legacy.signup-enabled:true}") private val legacySignUpEnabled: Boolean
) {
    private val log = LoggerFactory.getLogger(javaClass)

    /**
     * Verified against when the address is unknown or has no password, so that
     * every sign-in runs one BCrypt verification at the encoder's cost and the
     * time does not tell whether an address is registered (#146).
     */
    private val unusableHash: String = passwordEncoder.encode(UUID.randomUUID().toString())

    @Transactional
    fun signUp(cmd: SignUpCommand): AuthResult {
        // Closed once sign-up goes through Cognito: one answer for every address, before
        // any lookup (#146). Open, a registered address still answers 409.
        if (!legacySignUpEnabled) {
            throw SignUpClosedException()
        }
        val exists = userRepository.findByEmail(cmd.email)
        if (exists != null) {
            throw EmailAlreadyExistsException()
        }

        val user = User(
            email = cmd.email,
            passwordHash = passwordEncoder.encode(cmd.password),
            name = cmd.name,
            role = UserRole.USER
        )
        val id = try {
            userRepository.create(user)
        } catch (e: DuplicateKeyException) {
            // Another sign-up took the address after the check above.
            throw EmailAlreadyExistsException()
        }

        val created = userRepository.findById(id)
            ?: throw UserCreationFailedException()

        val token = jwtTokenProvider.createAccessToken(
            userId = requireNotNull(created.id),
            email = created.email,
            role = created.role.name
        )

        return AuthResult(accessToken = token, user = created)
    }

    @Transactional(readOnly = true)
    fun login(cmd: LoginCommand): AuthResult {
        val user = userRepository.findByEmail(cmd.email)
        val passwordHash = user?.passwordHash
        // An unknown address and a Cognito-only member (no password here) are refused
        // like a wrong password, after the same single BCrypt verification.
        val matches = passwordEncoder.matches(cmd.password, passwordHash ?: unusableHash)
        if (user == null || passwordHash == null || !matches) {
            throw InvalidCredentialsException()
        }
        // An administrator signs in through Cognito once legacy ADMIN is off. Refused
        // after the password check, with the same answer as a wrong password.
        if (!legacyAdminAccess.allows(user.role.name)) {
            log.warn("Legacy sign-in refused: legacy ADMIN is disabled (userId={})", user.id)
            throw InvalidCredentialsException()
        }

        val token = jwtTokenProvider.createAccessToken(
            userId = requireNotNull(user.id),
            email = user.email,
            role = user.role.name
        )

        return AuthResult(accessToken = token, user = user)
    }

    @Transactional(readOnly = true)
    fun getById(id: Long): User? = userRepository.findById(id)
}
