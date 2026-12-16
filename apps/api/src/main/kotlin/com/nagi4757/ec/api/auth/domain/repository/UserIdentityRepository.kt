package com.nagi4757.ec.api.auth.domain.repository

import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.LinkedUser

interface UserIdentityRepository {
    /** The user this identity is linked to, or null when it is not linked. */
    fun findLinkedUser(identity: ExternalIdentity): LinkedUser?

    /**
     * Links the identity to the user.
     *
     * @throws com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException when the
     *   identity is already linked (to this or another user), or the user already has
     *   an identity at this issuer. The database's unique keys decide, so two
     *   concurrent links cannot both succeed.
     */
    fun link(userId: Long, identity: ExternalIdentity)
}
