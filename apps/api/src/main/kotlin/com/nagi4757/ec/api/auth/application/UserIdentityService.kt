package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.LinkedUser
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserIdentityRepository
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.EmailAlreadyExistsException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.common.error.UserCreationFailedException
import org.springframework.dao.DuplicateKeyException
import org.springframework.stereotype.Service
import org.springframework.transaction.annotation.Transactional

/**
 * Maps external sign-in identities to internal users (ADR-002).
 *
 * Nothing here links by email address. A link to an existing user is created
 * only by [link], which the administrator-controlled linking procedure calls
 * after both sides have proved ownership; signing in never creates one. A new
 * member gets a new user and its link together ([registerUser]).
 */
@Service
class UserIdentityService(
    private val userIdentityRepository: UserIdentityRepository,
    private val userRepository: UserRepository
) {
    /** The linked user, read from the database on every call, or null when unlinked. */
    @Transactional(readOnly = true)
    fun findLinkedUser(identity: ExternalIdentity): LinkedUser? =
        userIdentityRepository.findLinkedUser(identity)

    /**
     * Links [identity] to the existing user [userId].
     *
     * The user row is locked first, so two links for the same user run one after
     * the other; the unique keys reject a second link of the same identity, also
     * to another user at the same time.
     *
     * @throws ResourceNotFoundException with USER_NOT_FOUND when the user does not exist.
     * @throws com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException when the
     *   identity or the user is already linked at this issuer.
     */
    @Transactional
    fun link(userId: Long, identity: ExternalIdentity) {
        if (!userRepository.lockForUpdate(userId)) {
            throw ResourceNotFoundException(ApiErrorCode.USER_NOT_FOUND)
        }
        userIdentityRepository.link(userId, identity)
    }

    /**
     * Creates a `USER` without a password (Cognito holds it) and links
     * [identity] to it, in one transaction: either both rows exist or neither.
     *
     * @throws EmailAlreadyExistsException when a user has this address already;
     *   that user is never linked here.
     * @throws com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException when
     *   the identity is linked already (a concurrent registration won).
     */
    @Transactional
    fun registerUser(email: String, name: String, identity: ExternalIdentity): User {
        val userId = try {
            userRepository.create(User(email = email, passwordHash = null, name = name, role = UserRole.USER))
        } catch (e: DuplicateKeyException) {
            throw EmailAlreadyExistsException()
        }
        userIdentityRepository.link(userId, identity)
        return userRepository.findById(userId) ?: throw UserCreationFailedException()
    }

    /**
     * Sets the user's email address to [email], a verified address read from
     * the identity provider. The user row is locked, so concurrent changes run
     * one after the other; `users.id`, the links and the orders stay as they are.
     *
     * @throws ResourceNotFoundException with USER_NOT_FOUND when the user does not exist.
     * @throws EmailAlreadyExistsException when another user has this address;
     *   nothing is linked or merged.
     */
    @Transactional
    fun updateEmail(userId: Long, email: String): User {
        if (!userRepository.lockForUpdate(userId)) {
            throw ResourceNotFoundException(ApiErrorCode.USER_NOT_FOUND)
        }
        val user = userRepository.findById(userId) ?: throw ResourceNotFoundException(ApiErrorCode.USER_NOT_FOUND)
        if (user.email == email) {
            return user
        }
        try {
            userRepository.updateEmail(userId, email)
        } catch (e: DuplicateKeyException) {
            throw EmailAlreadyExistsException()
        }
        return user.copy(email = email)
    }
}
