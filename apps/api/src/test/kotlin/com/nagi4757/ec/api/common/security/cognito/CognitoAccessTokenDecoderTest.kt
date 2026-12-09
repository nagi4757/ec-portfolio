package com.nagi4757.ec.api.common.security.cognito

import ch.qos.logback.classic.Level
import ch.qos.logback.classic.Logger
import ch.qos.logback.classic.spi.ILoggingEvent
import ch.qos.logback.core.read.ListAppender
import com.nagi4757.ec.api.auth.application.UserIdentityService
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ADMIN_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.STORE_CLIENT_ID
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.JwksAnswer
import com.nimbusds.jwt.JWTClaimsSet
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertDoesNotThrow
import org.junit.jupiter.api.assertThrows
import org.mockito.Mockito.mock
import org.slf4j.LoggerFactory
import org.springframework.security.oauth2.jwt.JwtDecoder
import org.springframework.security.oauth2.jwt.JwtException
import java.time.Duration
import java.time.Instant
import java.util.UUID

/**
 * The decoder against a local JWKS endpoint that counts its requests: key
 * caching, unknown key IDs, key rotation, JWKS failures, claim types, and what
 * a rejection writes to the log. One decoder and one endpoint per test.
 */
class CognitoAccessTokenDecoderTest {
    private val tokens = CognitoTestTokens()
    private val properties = CognitoProperties(
        enabled = true,
        issuer = ISSUER,
        jwkSetUri = tokens.jwkSetUri,
        storeClientId = STORE_CLIENT_ID,
        adminClientId = ADMIN_CLIENT_ID
    )
    private val decoder: JwtDecoder = CognitoAccessTokenDecoder.create(properties)

    @AfterEach
    fun stop() = tokens.close()

    @Test
    fun `the key set is fetched once and then served from the cache`() {
        repeat(5) { decoder.decode(tokens.sign(tokens.claims())) }

        assertThat(tokens.jwksRequests.get()).isEqualTo(1)
    }

    @Test
    fun `tokens with unknown key IDs fetch the JWKS at most twice per interval and known keys keep working`() {
        decoder.decode(tokens.sign(tokens.claims()))

        repeat(20) {
            val stranger = tokens.newKey("unknown-${UUID.randomUUID()}")
            assertThrows<JwtException> { decoder.decode(tokens.sign(tokens.claims(), key = stranger)) }
        }

        assertThat(tokens.jwksRequests.get()).isLessThanOrEqualTo(2)
        assertDoesNotThrow { decoder.decode(tokens.sign(tokens.claims())) }
        assertThat(tokens.jwksRequests.get()).isLessThanOrEqualTo(2)
    }

    @Test
    fun `a rotated signing key is accepted on its first token`() {
        decoder.decode(tokens.sign(tokens.claims()))
        val rotated = tokens.newKey("test-key-2")
        tokens.serve(tokens.signingKey, rotated)

        assertDoesNotThrow { decoder.decode(tokens.sign(tokens.claims(), key = rotated)) }
        assertThat(tokens.jwksRequests.get()).isEqualTo(2)
    }

    @Test
    fun `a JWKS that does not answer rejects the token within the timeout`() {
        tokens.jwksAnswer = JwksAnswer.NO_ANSWER
        val started = Instant.now()

        assertThrows<JwtException> { decoder.decode(tokens.sign(tokens.claims())) }

        assertThat(Duration.between(started, Instant.now()))
            .isLessThan(CognitoAccessTokenDecoder.JWKS_TIMEOUT.multipliedBy(3))
    }

    @Test
    fun `a JWKS error status rejects the token`() {
        tokens.jwksAnswer = JwksAnswer.SERVER_ERROR

        assertThrows<JwtException> { decoder.decode(tokens.sign(tokens.claims())) }
    }

    @Test
    fun `a malformed key set rejects the token`() {
        tokens.jwksAnswer = JwksAnswer.MALFORMED

        assertThrows<JwtException> { decoder.decode(tokens.sign(tokens.claims())) }
    }

    @Test
    fun `claims without Cognito's types are rejected instead of converted`() {
        listOf(
            "cognito:groups" to "admin",
            "cognito:groups" to listOf("admin", 1),
            "client_id" to 12345,
            "token_use" to listOf("access"),
            "scope" to listOf("openid")
        ).forEach { (name, value) ->
            val claims = JWTClaimsSet.Builder(tokens.claims(clientId = ADMIN_CLIENT_ID)).claim(name, value).build()

            assertThrows<JwtException>("$name = $value") { decoder.decode(tokens.sign(claims)) }
        }
    }

    @Test
    fun `the openid scope is matched as a whole scope value`() {
        assertDoesNotThrow { decoder.decode(tokens.sign(tokens.claims(scope = "openid email aws.cognito.signin.user.admin"))) }
        listOf("aws.cognito.signin.user.admin", "email aws.cognito.signin.user.admin", "openidx email", "OPENID", "")
            .forEach { scope ->
                assertThrows<JwtException>(scope) { decoder.decode(tokens.sign(tokens.claims(scope = scope))) }
            }
    }

    @Test
    fun `a rejected token is logged without the token or its claims`() {
        val logger = LoggerFactory.getLogger(CognitoAuthenticator::class.java) as Logger
        val appender = ListAppender<ILoggingEvent>().apply { start() }
        val previousLevel = logger.level
        logger.level = Level.DEBUG
        logger.addAppender(appender)
        try {
            val authenticator = CognitoAuthenticator(properties, decoder, mock(UserIdentityService::class.java))
            val subject = UUID.randomUUID().toString()
            val email = "secret-${UUID.randomUUID()}@example.test"
            val rejected = listOf(
                tokens.sign(tokens.claims(subject = subject, email = email, expiresAt = Instant.now().minusSeconds(600))),
                tokens.sign(tokens.claims(subject = subject, email = email), key = tokens.forgedKey),
                tokens.sign(JWTClaimsSet.Builder(tokens.claims(subject = subject, email = email)).claim("scope", 1).build()),
                tokens.sign(tokens.claims(subject = subject, email = email), key = tokens.newKey("unknown"))
            )

            rejected.forEach { assertThat(authenticator.authenticate(it)).isEqualTo(CognitoAuthenticator.Result.Rejected) }

            val logged = appender.list.joinToString("\n") { it.formattedMessage }
            assertThat(appender.list).hasSize(rejected.size)
            rejected.flatMap { it.split('.') }.filter { it.isNotEmpty() }.forEach { part ->
                assertThat(logged).doesNotContain(part)
            }
            assertThat(logged).doesNotContain(subject).doesNotContain(email)
        } finally {
            logger.detachAppender(appender)
            logger.level = previousLevel
        }
    }
}
