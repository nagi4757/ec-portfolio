package com.nagi4757.ec.api.auth.infra

import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.LinkedUser
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserIdentityRepository
import com.nagi4757.ec.api.auth.infra.mapper.UserIdentityMapper
import com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException
import org.springframework.dao.DuplicateKeyException
import org.springframework.stereotype.Repository

@Repository
class MyBatisUserIdentityRepository(
    private val mapper: UserIdentityMapper
) : UserIdentityRepository {
    override fun findLinkedUser(identity: ExternalIdentity): LinkedUser? =
        mapper.selectLinkedUser(identity.issuer, identity.subject)?.let { record ->
            LinkedUser(
                userId = requireNotNull(record.userId) { "user_id is missing" },
                email = requireNotNull(record.email) { "email is missing" },
                role = UserRole.valueOf(requireNotNull(record.role) { "role is missing" })
            )
        }

    override fun link(userId: Long, identity: ExternalIdentity) {
        try {
            mapper.insert(userId, identity.issuer, identity.subject)
        } catch (e: DuplicateKeyException) {
            throw IdentityAlreadyLinkedException()
        }
    }
}
