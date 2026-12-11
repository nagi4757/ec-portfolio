package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.auth.application.CognitoMemberService
import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.LinkedUser
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserIdentityRepository
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import org.apache.ibatis.mapping.Environment
import org.apache.ibatis.session.Configuration
import org.apache.ibatis.session.SqlSessionFactory
import org.apache.ibatis.transaction.jdbc.JdbcTransactionFactory
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.Test
import org.mockito.ArgumentCaptor
import org.mockito.Mockito.mock
import org.mockito.Mockito.verify
import org.mockito.Mockito.verifyNoInteractions
import org.mockito.Mockito.`when`
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.context.TestConfiguration
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Import
import org.springframework.http.MediaType
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.context.bean.override.mockito.MockitoBean
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.ResultActionsDsl
import org.springframework.test.web.servlet.get
import org.springframework.test.web.servlet.post
import javax.sql.DataSource
import kotlin.test.assertEquals

/**
 * Who reaches the Cognito account endpoints (CognitoAccountAccess), with the
 * service mocked. What the service does is in CognitoMemberServiceTest and,
 * against MariaDB, CognitoRegistrationIntegrationTest.
 */
@ActiveProfiles("test")
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.MOCK)
@AutoConfigureMockMvc
@Import(CognitoAccountSecurityTest.TestApiConfig::class)
class CognitoAccountSecurityTest(
    @Autowired private val mockMvc: MockMvc,
    @Autowired private val jwtTokenProvider: JwtTokenProvider
) {
    @MockitoBean
    private lateinit var userIdentityRepository: UserIdentityRepository

    @MockitoBean
    private lateinit var cognitoMemberService: CognitoMemberService

    @Test
    fun `an unlinked identity registers with a Store token`() {
        val subject = "4f1c2b7e-0000-4000-8000-000000000101"
        `when`(cognitoMemberService.register(anyToken(), anyName()))
            .thenReturn(CognitoMemberService.Registration(member(USER_ID), created = true))

        register(tokens.sign(tokens.claims(subject = subject)), """{"name":"  Member  "}""").andExpect {
            status { isCreated() }
            jsonPath("$.id") { value(USER_ID) }
            jsonPath("$.role") { value("USER") }
        }

        val token = ArgumentCaptor.forClass(VerifiedCognitoToken::class.java)
        val name = ArgumentCaptor.forClass(String::class.java)
        verify(cognitoMemberService).register(token.capture() ?: PLACEHOLDER, name.capture() ?: "")
        assertEquals(ExternalIdentity(ISSUER, subject), token.value.identity)
        assertEquals(CognitoClient.STORE, token.value.client)
        assertEquals("Member", name.value)
    }

    @Test
    fun `an email address in the request body is ignored`() {
        `when`(cognitoMemberService.register(anyToken(), anyName()))
            .thenReturn(CognitoMemberService.Registration(member(USER_ID), created = true))

        register(tokens.sign(tokens.claims()), """{"name":"Member","email":"victim@example.test","email_verified":true}""")
            .andExpect { status { isCreated() } }
    }

    @Test
    fun `a repeated registration answers 200 with the registered member, never ADMIN for a Store token`() {
        `when`(cognitoMemberService.register(anyToken(), anyName()))
            .thenReturn(CognitoMemberService.Registration(member(ADMIN_ID, UserRole.ADMIN), created = false))

        register(tokens.sign(tokens.claims()), """{"name":"Member"}""").andExpect {
            status { isOk() }
            jsonPath("$.role") { value("USER") }
        }
    }

    @Test
    fun `registration is refused for an Admin-client token, a legacy token, no token and a forged token`() {
        listOf(
            tokens.sign(tokens.claims(clientId = ADMIN_CLIENT_ID)) to 401,
            jwtTokenProvider.createAccessToken(USER_ID, "legacy@example.test", "USER") to 403,
            null to 401,
            tokens.sign(tokens.claims(), key = tokens.forgedKey) to 401
        ).forEach { (token, status) ->
            register(token, """{"name":"Member"}""").andExpect { status { isEqualTo(status) } }
        }
        verifyNoInteractions(cognitoMemberService)
    }

    @Test
    fun `a blank or too long name is a validation error`() {
        listOf("""{"name":" "}""", """{"name":"${"x".repeat(101)}"}""", """{}""").forEach { body ->
            register(tokens.sign(tokens.claims()), body).andExpect {
                status { isBadRequest() }
            }
        }
        verifyNoInteractions(cognitoMemberService)
    }

    @Test
    fun `an unlinked identity still gets IDENTITY_NOT_LINKED on every other protected endpoint`() {
        mockMvc.get("/api/user/auth/me") {
            header("Authorization", "Bearer ${tokens.sign(tokens.claims())}")
        }.andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("IDENTITY_NOT_LINKED") }
        }
        emailSync(tokens.sign(tokens.claims())).andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("IDENTITY_NOT_LINKED") }
        }
    }

    @Test
    fun `the email refresh is for a linked member's Store token only`() {
        val subject = linked(USER_ID)
        `when`(cognitoMemberService.syncEmail(anyToken(), anyLongValue())).thenReturn(member(USER_ID))

        emailSync(tokens.sign(tokens.claims(subject = subject))).andExpect {
            status { isOk() }
            jsonPath("$.id") { value(USER_ID) }
        }
        emailSync(tokens.sign(tokens.claims(subject = subject, clientId = ADMIN_CLIENT_ID, groups = listOf("admin"))))
            .andExpect { status { isForbidden() } }
        emailSync(jwtTokenProvider.createAccessToken(USER_ID, "legacy@example.test", "USER"))
            .andExpect { status { isForbidden() } }
    }

    private fun linked(userId: Long): String {
        val subject = "4f1c2b7e-0000-4000-8000-${userId.toString().padStart(12, '0')}"
        `when`(userIdentityRepository.findLinkedUser(ExternalIdentity(ISSUER, subject)))
            .thenReturn(LinkedUser(userId, "member@example.test", UserRole.USER))
        return subject
    }

    private fun member(id: Long, role: UserRole = UserRole.USER) =
        User(id = id, email = "member@example.test", passwordHash = null, name = "Member", role = role)

    private fun register(token: String?, body: String): ResultActionsDsl =
        mockMvc.post(CognitoAccountAccess.REGISTRATION_PATH) {
            token?.let { header("Authorization", "Bearer $it") }
            contentType = MediaType.APPLICATION_JSON
            content = body
        }

    private fun emailSync(token: String): ResultActionsDsl =
        mockMvc.post(CognitoAccountAccess.EMAIL_SYNC_PATH) {
            header("Authorization", "Bearer $token")
        }

    private fun anyToken(): VerifiedCognitoToken =
        org.mockito.ArgumentMatchers.any(VerifiedCognitoToken::class.java) ?: PLACEHOLDER

    private fun anyName(): String = org.mockito.ArgumentMatchers.anyString() ?: ""
    private fun anyLongValue(): Long = org.mockito.ArgumentMatchers.anyLong()

    @TestConfiguration
    class TestApiConfig {
        @Bean
        fun sqlSessionFactory(): SqlSessionFactory =
            mock(SqlSessionFactory::class.java).apply {
                val cfg = Configuration().apply {
                    environment = Environment("test", JdbcTransactionFactory(), mock(DataSource::class.java))
                }
                `when`(configuration).thenReturn(cfg)
            }
    }

    companion object {
        private const val USER_ID = 7L
        private const val ADMIN_ID = 9L

        /** Kotlin needs a non-null value where Mockito's matchers and captors return null. */
        private val PLACEHOLDER = VerifiedCognitoToken(ExternalIdentity(ISSUER, "placeholder"), CognitoClient.STORE, "placeholder")

        private val tokens = CognitoTestTokens()

        @JvmStatic
        @DynamicPropertySource
        fun cognito(registry: DynamicPropertyRegistry) {
            registry.add("app.auth.cognito.enabled") { "true" }
            registry.add("app.auth.cognito.issuer") { ISSUER }
            registry.add("app.auth.cognito.jwk-set-uri") { tokens.jwkSetUri }
            registry.add("app.auth.cognito.managed-login-url") { CognitoTestTokens.MANAGED_LOGIN_URL }
            registry.add("app.auth.cognito.store-client-id") { STORE_CLIENT_ID }
            registry.add("app.auth.cognito.admin-client-id") { ADMIN_CLIENT_ID }
        }

        @JvmStatic
        @AfterAll
        fun stopJwks() = tokens.close()
    }
}
