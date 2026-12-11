package com.nagi4757.ec.api.auth.application

import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.LinkedUser
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ApplicationException
import com.nagi4757.ec.api.common.error.EmailAlreadyExistsException
import com.nagi4757.ec.api.common.error.IdentityAlreadyLinkedException
import com.nagi4757.ec.api.common.security.cognito.CognitoClient
import com.nagi4757.ec.api.common.security.cognito.CognitoUserInfo
import com.nagi4757.ec.api.common.security.cognito.CognitoUserInfoClient
import com.nagi4757.ec.api.common.security.cognito.VerifiedCognitoToken
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.mockito.Mockito.mock
import org.mockito.Mockito.never
import org.mockito.Mockito.verify
import org.mockito.Mockito.verifyNoInteractions
import org.mockito.Mockito.`when`
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * The rules around the UserInfo answer and the races, over mocks. The
 * transactions and unique keys themselves run against MariaDB in
 * CognitoRegistrationIntegrationTest.
 */
class CognitoMemberServiceTest {
    private val userInfoClient = mock(CognitoUserInfoClient::class.java)
    private val identities = mock(UserIdentityService::class.java)
    private val users = mock(UserRepository::class.java)
    private val service = CognitoMemberService(userInfoClient, identities, users)

    private val identity = ExternalIdentity(
        "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_TestPool1",
        "4f1c2b7e-0000-4000-8000-000000000001"
    )
    private val token = VerifiedCognitoToken(identity, CognitoClient.STORE, "test-only-token")
    private val member = User(id = 7L, email = "member@example.test", passwordHash = null, name = "Member", role = UserRole.USER)

    @Test
    fun `a new identity with a verified address becomes a USER`() {
        verified("member@example.test")
        `when`(identities.registerUser("member@example.test", "Member", identity)).thenReturn(member)

        val registration = service.register(token, "Member")

        assertTrue(registration.created)
        assertEquals(member, registration.user)
    }

    @Test
    fun `an identity already registered is returned without asking Cognito`() {
        linkedTo(7L)

        val registration = service.register(token, "Member")

        assertFalse(registration.created)
        assertEquals(7L, registration.user.id)
        verifyNoInteractions(userInfoClient)
    }

    @Test
    fun `an address that is not verified, missing or malformed is refused before anything is written`() {
        listOf(
            CognitoUserInfo(identity.subject, "member@example.test", emailVerified = false),
            CognitoUserInfo(identity.subject, null, emailVerified = true),
            CognitoUserInfo(identity.subject, " ", emailVerified = true),
            CognitoUserInfo(identity.subject, "not-an-address", emailVerified = true),
            CognitoUserInfo(identity.subject, "a".repeat(250) + "@x.test", emailVerified = true)
        ).forEach { info ->
            `when`(userInfoClient.fetch(token)).thenReturn(info)
            assertEquals(ApiErrorCode.EMAIL_NOT_VERIFIED, assertThrows<ApplicationException>("$info") { service.register(token, "Member") }.errorCode)
        }
        verify(identities, never()).registerUser(anyString(), anyString(), anyIdentity())
    }

    @Test
    fun `a UserInfo answer for another subject is refused`() {
        `when`(userInfoClient.fetch(token)).thenReturn(CognitoUserInfo("someone-else", "member@example.test", emailVerified = true))

        assertEquals(ApiErrorCode.UNAUTHORIZED, assertThrows<ApplicationException> { service.register(token, "Member") }.errorCode)
        verify(identities, never()).registerUser(anyString(), anyString(), anyIdentity())
    }

    @Test
    fun `an address of another user is refused and nothing is linked`() {
        verified("legacy@example.test")
        `when`(identities.registerUser("legacy@example.test", "Member", identity)).thenThrow(EmailAlreadyExistsException())

        assertThrows<EmailAlreadyExistsException> { service.register(token, "Member") }
        verify(identities, never()).link(anyLong(), anyIdentity())
    }

    @Test
    fun `losing a race to a concurrent registration of the same identity returns the winner`() {
        verified("member@example.test")
        `when`(identities.findLinkedUser(identity)).thenReturn(null, LinkedUser(7L, "member@example.test", UserRole.USER))
        `when`(identities.registerUser("member@example.test", "Member", identity)).thenThrow(EmailAlreadyExistsException())
        `when`(users.findById(7L)).thenReturn(member)

        val registration = service.register(token, "Member")

        assertFalse(registration.created)
        assertEquals(7L, registration.user.id)
    }

    @Test
    fun `an identity linked concurrently is returned, not reported as a conflict`() {
        verified("member@example.test")
        `when`(identities.findLinkedUser(identity)).thenReturn(null, LinkedUser(7L, "member@example.test", UserRole.USER))
        `when`(identities.registerUser("member@example.test", "Member", identity)).thenThrow(IdentityAlreadyLinkedException())
        `when`(users.findById(7L)).thenReturn(member)

        assertFalse(service.register(token, "Member").created)
    }

    @Test
    fun `the email refresh writes the verified address of the caller's own linked user`() {
        linkedTo(7L)
        verified("new@example.test")
        `when`(identities.updateEmail(7L, "new@example.test")).thenReturn(member.copy(email = "new@example.test"))

        assertEquals("new@example.test", service.syncEmail(token, 7L).email)
    }

    @Test
    fun `the email refresh refuses an identity linked to another user or to none`() {
        assertEquals(ApiErrorCode.IDENTITY_NOT_LINKED, assertThrows<ApplicationException> { service.syncEmail(token, 7L) }.errorCode)
        linkedTo(8L)
        assertEquals(ApiErrorCode.IDENTITY_NOT_LINKED, assertThrows<ApplicationException> { service.syncEmail(token, 7L) }.errorCode)
        verifyNoInteractions(userInfoClient)
    }

    @Test
    fun `the email refresh refuses an address that is not verified`() {
        linkedTo(7L)
        `when`(userInfoClient.fetch(token)).thenReturn(CognitoUserInfo(identity.subject, "new@example.test", emailVerified = false))

        assertEquals(ApiErrorCode.EMAIL_NOT_VERIFIED, assertThrows<ApplicationException> { service.syncEmail(token, 7L) }.errorCode)
        verify(identities, never()).updateEmail(anyLong(), anyString())
    }

    private fun verified(email: String) {
        `when`(userInfoClient.fetch(token)).thenReturn(CognitoUserInfo(identity.subject, email, emailVerified = true))
    }

    private fun linkedTo(userId: Long) {
        `when`(identities.findLinkedUser(identity)).thenReturn(LinkedUser(userId, "member@example.test", UserRole.USER))
        `when`(users.findById(userId)).thenReturn(member.copy(id = userId))
    }

    // Kotlin-safe matchers: Mockito's any() returns null for non-null parameters.
    private fun anyString(): String = org.mockito.ArgumentMatchers.anyString() ?: ""
    private fun anyLong(): Long = org.mockito.ArgumentMatchers.anyLong()
    private fun anyIdentity(): ExternalIdentity =
        org.mockito.ArgumentMatchers.any(ExternalIdentity::class.java) ?: identity
}
