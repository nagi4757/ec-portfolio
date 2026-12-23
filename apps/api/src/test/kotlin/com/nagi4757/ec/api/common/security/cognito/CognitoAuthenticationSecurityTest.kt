package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.auth.application.AuthService
import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.auth.domain.model.User
import com.nagi4757.ec.api.auth.domain.model.LinkedUser
import com.nagi4757.ec.api.auth.domain.model.UserRole
import com.nagi4757.ec.api.auth.domain.repository.UserIdentityRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.common.logging.CorrelationIdContext
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.common.security.JwtUserClaims
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import com.nagi4757.ec.api.order.application.OrderService
import com.nimbusds.jose.JWSAlgorithm
import com.nimbusds.jwt.JWTClaimsSet
import org.apache.ibatis.mapping.Environment
import org.apache.ibatis.session.Configuration
import org.apache.ibatis.session.SqlSessionFactory
import org.apache.ibatis.transaction.jdbc.JdbcTransactionFactory
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.Test
import org.mockito.Mockito.mock
import org.mockito.Mockito.verify
import org.mockito.Mockito.verifyNoInteractions
import org.mockito.Mockito.verifyNoMoreInteractions
import org.mockito.Mockito.`when`
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.test.context.TestConfiguration
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Import
import org.springframework.security.core.context.SecurityContextHolder
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.context.bean.override.mockito.MockitoBean
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.ResultActionsDsl
import org.springframework.test.web.servlet.get
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.RestController
import java.time.Instant
import javax.sql.DataSource

/**
 * Cognito access tokens with the flag on (ADR-002), against a local JWKS and
 * RSA-signed test tokens. The identity lookup is the real service over a
 * mocked repository; the database side is covered by UserIdentityIntegrationTest.
 */
@ActiveProfiles("test")
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.MOCK)
@AutoConfigureMockMvc
@Import(CognitoAuthenticationSecurityTest.TestApiConfig::class)
class CognitoAuthenticationSecurityTest(
    @Autowired private val mockMvc: MockMvc,
    @Autowired private val jwtTokenProvider: JwtTokenProvider
) {
    @MockitoBean
    private lateinit var userIdentityRepository: UserIdentityRepository

    @MockitoBean
    private lateinit var orderService: OrderService

    @MockitoBean
    private lateinit var authService: AuthService

    // Normal tokens

    @Test
    fun `a Store access token of a linked user authenticates as that user from the database`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        get(USER_PATH, tokens.sign(tokens.claims(subject = subject))).andExpect {
            status { isOk() }
            content { string("$USER_ID:USER:user@example.test") }
        }
        verify(userIdentityRepository).findLinkedUser(ExternalIdentity(ISSUER, subject))
    }

    @Test
    fun `an Admin access token meeting all three conditions reaches the admin API`() {
        val subject = linked(ADMIN_ID, "admin@example.test", UserRole.ADMIN)
        val token = tokens.sign(tokens.claims(subject = subject, clientId = ADMIN_CLIENT_ID, groups = listOf("admin")))

        get(ADMIN_PATH, token).andExpect {
            status { isOk() }
            content { string("admin:$ADMIN_ID") }
        }
        get(USER_PATH, token).andExpect { content { string("$ADMIN_ID:ADMIN:admin@example.test") } }
    }

    @Test
    fun `an expired token within the 60 second clock skew is still accepted`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        get(USER_PATH, tokens.sign(tokens.claims(subject = subject, expiresAt = Instant.now().minusSeconds(30))))
            .andExpect { status { isOk() } }
    }

    // Rejected tokens: 401 UNAUTHORIZED, and the identity is never looked up

    @Test
    fun `a token from another issuer is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)
        val otherPool = "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_OtherPool"

        expectRejected(tokens.sign(tokens.claims(subject = subject, issuer = otherPool)))
    }

    @Test
    fun `a token with a forged signature is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.sign(tokens.claims(subject = subject), key = tokens.forgedKey))
    }

    @Test
    fun `a token signed with an algorithm other than RS256 is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.sign(tokens.claims(subject = subject), algorithm = JWSAlgorithm.RS512))
    }

    @Test
    fun `an unsigned token is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.unsigned(tokens.claims(subject = subject)))
    }

    @Test
    fun `a Cognito-issuer token signed with the legacy HS256 secret never falls back to the legacy path`() {
        // Without the Cognito issuer, the legacy path accepts exactly these claims.
        val legacyClaims = JWTClaimsSet.Builder()
            .subject(ADMIN_ID.toString())
            .claim("email", "admin@example.test")
            .claim("role", "ADMIN")
            .expirationTime(java.util.Date.from(Instant.now().plusSeconds(600)))
            .build()
        get(ADMIN_PATH, tokens.signHs256(legacyClaims, LEGACY_SECRET)).andExpect { status { isOk() } }

        val withCognitoIssuer = JWTClaimsSet.Builder(legacyClaims).issuer(ISSUER).build()
        get(ADMIN_PATH, tokens.signHs256(withCognitoIssuer, LEGACY_SECRET)).andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("UNAUTHORIZED") }
        }
        verifyNoInteractions(userIdentityRepository)
    }

    @Test
    fun `an expired token beyond the clock skew is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.sign(tokens.claims(subject = subject, expiresAt = Instant.now().minusSeconds(120))))
    }

    @Test
    fun `a token without exp is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.sign(tokens.claims(subject = subject, expiresAt = null)))
    }

    @Test
    fun `a token not valid yet is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.sign(tokens.claims(subject = subject, notBefore = Instant.now().plusSeconds(300))))
    }

    @Test
    fun `an ID token is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)
        val idToken = tokens.claims(subject = subject, tokenUse = "id", clientId = null, scope = null, audience = STORE_CLIENT_ID)

        expectRejected(tokens.sign(idToken))
    }

    @Test
    fun `a token for an unknown or missing app client is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.sign(tokens.claims(subject = subject, clientId = "otherclient000000000000001")))
        expectRejected(tokens.sign(tokens.claims(subject = subject, clientId = null)))
    }

    @Test
    fun `a token from the SDK path without the openid scope is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.sign(tokens.claims(subject = subject, scope = "aws.cognito.signin.user.admin")))
        expectRejected(tokens.sign(tokens.claims(subject = subject, scope = null)))
    }

    @Test
    fun `a token carrying an aud claim is rejected when no audience is configured`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectRejected(tokens.sign(tokens.claims(subject = subject, audience = "https://api.example.test")))
    }

    // Identity mapping

    @Test
    fun `a valid token of an unlinked identity gets IDENTITY_NOT_LINKED on a protected endpoint`() {
        get(USER_PATH, tokens.sign(tokens.claims())).andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("IDENTITY_NOT_LINKED") }
            jsonPath("$.status") { value(401) }
        }
    }

    @Test
    fun `an unlinked identity still reaches public endpoints`() {
        get(PUBLIC_PATH, tokens.sign(tokens.claims())).andExpect {
            status { isOk() }
            content { string("public-ok") }
        }
    }

    @Test
    fun `an email address matching an existing user neither links nor authenticates`() {
        val subject = "4f1c2b7e-0000-4000-8000-000000000001"
        val token = tokens.sign(tokens.claims(subject = subject, email = "existing@example.test"))

        get(USER_PATH, token).andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("IDENTITY_NOT_LINKED") }
        }
        // Looked up by (issuer, sub) only; nothing is linked.
        verify(userIdentityRepository).findLinkedUser(ExternalIdentity(ISSUER, subject))
        verifyNoMoreInteractions(userIdentityRepository)
    }

    // Administrator access: all three conditions

    @Test
    fun `a Store token never reaches the admin API, also for an admin in the admin group`() {
        val subject = linked(ADMIN_ID, "admin@example.test", UserRole.ADMIN)
        val token = tokens.sign(tokens.claims(subject = subject, clientId = STORE_CLIENT_ID, groups = listOf("admin")))

        expectForbidden(token)
        get(USER_PATH, token).andExpect { content { string("$ADMIN_ID:USER:admin@example.test") } }
    }

    @Test
    fun `the database ADMIN role alone does not reach the admin API`() {
        val subject = linked(ADMIN_ID, "admin@example.test", UserRole.ADMIN)

        expectForbidden(tokens.sign(tokens.claims(subject = subject, clientId = ADMIN_CLIENT_ID)))
    }

    @Test
    fun `the Cognito admin group alone does not reach the admin API`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        expectForbidden(
            tokens.sign(tokens.claims(subject = subject, clientId = ADMIN_CLIENT_ID, groups = listOf("admin")))
        )
    }

    // Ownership

    @Test
    fun `another user's order is not found for a Cognito user`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)
        `when`(orderService.getOrder(USER_ID, OTHER_USERS_ORDER_ID))
            .thenThrow(ResourceNotFoundException(ApiErrorCode.ORDER_NOT_FOUND))

        get("/api/user/orders/$OTHER_USERS_ORDER_ID", tokens.sign(tokens.claims(subject = subject))).andExpect {
            status { isNotFound() }
            jsonPath("$.code") { value("ORDER_NOT_FOUND") }
        }
        verify(orderService).getOrder(USER_ID, OTHER_USERS_ORDER_ID)
    }

    // The legacy path is unchanged with the flag on

    @Test
    fun `legacy HS256 tokens keep working with Cognito enabled`() {
        get(USER_PATH, jwtTokenProvider.createAccessToken(USER_ID, "user@example.test", "USER"))
            .andExpect { content { string("$USER_ID:USER:user@example.test") } }
        get(ADMIN_PATH, jwtTokenProvider.createAccessToken(ADMIN_ID, "admin@example.test", "ADMIN"))
            .andExpect { status { isOk() } }
        get(USER_PATH, "not-a-jwt").andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("UNAUTHORIZED") }
        }
        verifyNoInteractions(userIdentityRepository)
    }

    // The role reported to the frontend is the one the request is authorized with

    @Test
    fun `me reports ADMIN only for a token that meets all three conditions`() {
        val subject = linked(ADMIN_ID, "admin@example.test", UserRole.ADMIN)
        storedUser(ADMIN_ID, "admin@example.test", UserRole.ADMIN)

        mapOf(
            tokens.claims(subject = subject, clientId = ADMIN_CLIENT_ID, groups = listOf("admin")) to "ADMIN",
            tokens.claims(subject = subject, clientId = STORE_CLIENT_ID, groups = listOf("admin")) to "USER",
            tokens.claims(subject = subject, clientId = ADMIN_CLIENT_ID) to "USER"
        ).forEach { (claims, role) ->
            get(ME_PATH, tokens.sign(claims)).andExpect {
                status { isOk() }
                jsonPath("$.id") { value(ADMIN_ID) }
                jsonPath("$.role") { value(role) }
            }
        }
    }

    @Test
    fun `me never reports ADMIN for a database USER in the admin group`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)
        storedUser(USER_ID, "user@example.test", UserRole.USER)

        get(ME_PATH, tokens.sign(tokens.claims(subject = subject, clientId = ADMIN_CLIENT_ID, groups = listOf("admin"))))
            .andExpect { jsonPath("$.role") { value("USER") } }
    }

    // Malformed tokens and issuers

    @Test
    fun `a groups claim that is not a list does not make an administrator`() {
        val subject = linked(ADMIN_ID, "admin@example.test", UserRole.ADMIN)
        val claims = JWTClaimsSet.Builder(tokens.claims(subject = subject, clientId = ADMIN_CLIENT_ID))
            .claim("cognito:groups", "admin")
            .build()

        get(ADMIN_PATH, tokens.sign(claims)).andExpect { status { isUnauthorized() } }
        verifyNoInteractions(userIdentityRepository)
    }

    @Test
    fun `an issuer that differs from the configured one in any character takes the legacy path and is rejected`() {
        val subject = linked(USER_ID, "user@example.test", UserRole.USER)

        listOf("$ISSUER/", ISSUER.uppercase(), "$ISSUER ", ISSUER.replace("https://", "http://")).forEach { issuer ->
            expectRejected(tokens.sign(tokens.claims(subject = subject, issuer = issuer)))
        }
    }

    @Test
    fun `malformed bearer values are rejected without reaching either decoder's lookup`() {
        listOf("a.b.c", "not-a-jwt", "e30.e30.", "${tokens.sign(tokens.claims())}.extra").forEach { token ->
            expectRejected(token)
        }
    }

    private fun storedUser(userId: Long, email: String, role: UserRole) {
        `when`(authService.getById(userId)).thenReturn(
            User(id = userId, email = email, passwordHash = "test-only-password-hash", name = "Test", role = role)
        )
    }

    private fun linked(userId: Long, email: String, role: UserRole): String {
        val subject = "4f1c2b7e-0000-4000-8000-${userId.toString().padStart(12, '0')}"
        `when`(userIdentityRepository.findLinkedUser(ExternalIdentity(ISSUER, subject)))
            .thenReturn(LinkedUser(userId, email, role))
        return subject
    }

    private fun get(path: String, token: String): ResultActionsDsl =
        mockMvc.get(path) {
            header("Authorization", "Bearer $token")
            header(CorrelationIdContext.HEADER_NAME, CORRELATION_ID)
        }

    private fun expectRejected(token: String) {
        get(USER_PATH, token).andExpect {
            status { isUnauthorized() }
            jsonPath("$.code") { value("UNAUTHORIZED") }
        }
        verifyNoInteractions(userIdentityRepository)
    }

    private fun expectForbidden(token: String) {
        get(ADMIN_PATH, token).andExpect {
            status { isForbidden() }
            jsonPath("$.code") { value("ACCESS_DENIED") }
        }
    }

    @RestController
    class CognitoPingController {
        @GetMapping(USER_PATH)
        fun user(): String = principal().let { "${it.userId}:${it.role}:${it.email}" }

        @GetMapping(ADMIN_PATH)
        fun admin(): String = "admin:${principal().userId}"

        @GetMapping(PUBLIC_PATH)
        fun public(): String = "public-ok"

        private fun principal(): JwtUserClaims =
            SecurityContextHolder.getContext().authentication!!.principal as JwtUserClaims
    }

    @TestConfiguration
    class TestApiConfig {
        @Bean
        fun cognitoPingController(): CognitoPingController = CognitoPingController()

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
        private const val USER_PATH = "/api/user/cognito-ping"
        private const val ADMIN_PATH = "/api/admin/cognito-ping"
        private const val PUBLIC_PATH = "/api/public/cognito-ping"
        private const val ME_PATH = "/api/user/auth/me"
        private const val USER_ID = 7L
        private const val ADMIN_ID = 9L
        private const val OTHER_USERS_ORDER_ID = 501L
        private const val CORRELATION_ID = "5b0d7f8e-9a43-4c41-8e0d-7f3b1c2a9d10"
        private const val LEGACY_SECRET = "test-only-dummy-jwt-secret-at-least-32-bytes-long"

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
