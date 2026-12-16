package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.auth.domain.model.ExternalIdentity
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ApplicationException
import com.nagi4757.ec.api.common.security.cognito.CognitoTestTokens.Companion.ISSUER
import com.nagi4757.ec.api.common.security.cognito.CognitoTestUserInfo.Failure
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.springframework.web.client.RestClient
import java.time.Duration
import java.time.Instant
import java.util.UUID

class CognitoUserInfoClientTest {
    private val tokens = CognitoTestTokens()
    private val userInfo = CognitoTestUserInfo()
    private val client = CognitoUserInfoClient(userInfo.uri, RestClient.builder())
    private val subject = UUID.randomUUID().toString()
    private val token = VerifiedCognitoToken(
        ExternalIdentity(ISSUER, subject),
        CognitoClient.STORE,
        tokens.sign(tokens.claims(subject = subject))
    )

    @AfterEach
    fun stop() {
        userInfo.close()
        tokens.close()
    }

    @Test
    fun `reads the subject, the address and email_verified sent as a string, with the caller's token`() {
        userInfo.answer(subject, "member@example.test", emailVerified = "true")

        assertThat(client.fetch(token)).isEqualTo(CognitoUserInfo(subject, "member@example.test", emailVerified = true))
        assertThat(userInfo.lastAuthorization).isEqualTo("Bearer ${token.tokenValue}")
    }

    @Test
    fun `email_verified is true only for true or the string true`() {
        mapOf<Any?, Boolean>(true to true, "true" to true, "false" to false, false to false, "TRUE" to false, 1 to false, null to false)
            .forEach { (value, expected) ->
                userInfo.answer(subject, "member@example.test", emailVerified = value)
                assertThat(client.fetch(token).emailVerified).describedAs("$value").isEqualTo(expected)
            }
    }

    @Test
    fun `a token Cognito no longer accepts is UNAUTHORIZED`() {
        // No answer registered: the endpoint answers 401, as Cognito does for a revoked token.
        assertThat(assertThrows<ApplicationException> { client.fetch(token) }.errorCode).isEqualTo(ApiErrorCode.UNAUTHORIZED)
    }

    @Test
    fun `an error, a redirect, a body that is not JSON or one without a subject is IDENTITY_PROVIDER_UNAVAILABLE`() {
        listOf(Failure.SERVER_ERROR, Failure.REDIRECT, Failure.NOT_JSON).forEach { failure ->
            userInfo.failure = failure
            assertThat(assertThrows<ApplicationException>("$failure") { client.fetch(token) }.errorCode)
                .isEqualTo(ApiErrorCode.IDENTITY_PROVIDER_UNAVAILABLE)
        }
        userInfo.failure = Failure.NONE
        userInfo.answer(subject, "member@example.test", reportedSubject = "")
        assertThat(assertThrows<ApplicationException> { client.fetch(token) }.errorCode)
            .isEqualTo(ApiErrorCode.IDENTITY_PROVIDER_UNAVAILABLE)
    }

    @Test
    fun `an endpoint that does not answer fails within the timeout`() {
        userInfo.failure = Failure.NO_ANSWER
        val started = Instant.now()

        assertThat(assertThrows<ApplicationException> { client.fetch(token) }.errorCode)
            .isEqualTo(ApiErrorCode.IDENTITY_PROVIDER_UNAVAILABLE)
        assertThat(Duration.between(started, Instant.now())).isLessThan(CognitoUserInfoClient.TIMEOUT.multipliedBy(3))
    }

    @Test
    fun `the token is never printed`() {
        assertThat(token.toString()).doesNotContain(token.tokenValue).doesNotContain(subject)
    }
}
