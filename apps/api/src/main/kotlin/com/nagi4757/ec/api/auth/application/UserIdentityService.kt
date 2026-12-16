package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.LinkedUser
import com.nagi4757.ec.api.auth.domain.repository.UserIdentityRepository
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import org.springframework.stereotype.Service
import org.springframework.transaction.annotation.Transactional

/**
 * Maps external sign-in identities to internal users (ADR-002).
 *
 * Nothing here links by email address. A link is created only by [link], which
 * the administrator-controlled linking procedure calls after both sides have
 * proved ownership; signing in never creates one.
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
}
