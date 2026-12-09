package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.repository.UserIdentityRepository
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.mockito.Mockito.doThrow
import org.mockito.Mockito.inOrder
import org.mockito.Mockito.mock
import org.mockito.Mockito.verifyNoInteractions
import org.mockito.Mockito.`when`
import kotlin.test.assertEquals

class UserIdentityServiceTest {
    private val identities = mock(UserIdentityRepository::class.java)
    private val users = mock(UserRepository::class.java)
    private val service = UserIdentityService(identities, users)
    private val identity = ExternalIdentity(
        "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_TestPool1",
        "4f1c2b7e-0000-4000-8000-000000000001"
    )

    @Test
    fun `a link locks the user before inserting`() {
        `when`(users.lockForUpdate(7L)).thenReturn(true)

        service.link(7L, identity)

        val order = inOrder(users, identities)
        order.verify(users).lockForUpdate(7L)
        order.verify(identities).link(7L, identity)
    }

    @Test
    fun `a link to a missing user is USER_NOT_FOUND and inserts nothing`() {
        `when`(users.lockForUpdate(7L)).thenReturn(false)

        val error = assertThrows<ResourceNotFoundException> { service.link(7L, identity) }

        assertEquals(ApiErrorCode.USER_NOT_FOUND, error.errorCode)
        verifyNoInteractions(identities)
    }

    @Test
    fun `a second link of a linked identity is refused, not replaced`() {
        `when`(users.lockForUpdate(8L)).thenReturn(true)
        doThrow(IdentityAlreadyLinkedException()).`when`(identities).link(8L, identity)

        assertThrows<IdentityAlreadyLinkedException> { service.link(8L, identity) }
    }
}
