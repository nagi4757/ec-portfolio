package com.nagi4757.ec.api.common.security.cognito

import com.fasterxml.jackson.databind.JsonNode
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ApplicationException
import org.slf4j.LoggerFactory
import org.springframework.http.HttpHeaders
import org.springframework.http.MediaType
import org.springframework.http.client.JdkClientHttpRequestFactory
import org.springframework.web.client.RestClient
import org.springframework.web.client.RestClientException
import org.springframework.web.client.RestClientResponseException
import java.net.http.HttpClient
import java.time.Duration

/** What Cognito's UserInfo endpoint says about the signed-in user. */
data class CognitoUserInfo(
    val subject: String,
    val email: String?,
    val emailVerified: Boolean
)

/**
 * Calls the user pool's UserInfo endpoint (`<managed login>/oauth2/userInfo`)
 * with the caller's own access token (ADR-002, "Sign-up, account recovery and
 * account settings"). Cognito access tokens carry neither `email` nor
 * `email_verified`, so this is where the API reads them; it never trusts an
 * address the frontend sends.
 *
 * The address is fixed by [CognitoProperties]. Redirects are not followed,
 * connect and read time out after [TIMEOUT], and nothing is retried. The token
 * is sent only in the `Authorization` header and never logged.
 */
class CognitoUserInfoClient(userInfoUri: String, builder: RestClient.Builder) {
    private val restClient: RestClient = builder
        .baseUrl(userInfoUri)
        .requestFactory(
            JdkClientHttpRequestFactory(
                HttpClient.newBuilder()
                    .connectTimeout(TIMEOUT)
                    .followRedirects(HttpClient.Redirect.NEVER)
                    .build()
            ).apply { setReadTimeout(TIMEOUT) }
        )
        .build()

    fun fetch(token: VerifiedCognitoToken): CognitoUserInfo {
        val body = try {
            restClient.get()
                .header(HttpHeaders.AUTHORIZATION, "Bearer ${token.tokenValue}")
                .accept(MediaType.APPLICATION_JSON)
                .retrieve()
                .body(JsonNode::class.java)
        } catch (e: RestClientResponseException) {
            if (e.statusCode.value() == 401 || e.statusCode.value() == 403) {
                // Cognito no longer accepts the token (revoked, or signed out globally).
                throw ApplicationException(ApiErrorCode.UNAUTHORIZED)
            }
            log.warn("Cognito UserInfo answered HTTP {}", e.statusCode.value())
            throw ApplicationException(ApiErrorCode.IDENTITY_PROVIDER_UNAVAILABLE)
        } catch (e: RestClientException) {
            log.warn("Cognito UserInfo could not be read: {}", e.javaClass.simpleName)
            throw ApplicationException(ApiErrorCode.IDENTITY_PROVIDER_UNAVAILABLE)
        }
        return parse(body)
    }

    private fun parse(body: JsonNode?): CognitoUserInfo {
        val subject = body?.get("sub")?.takeIf { it.isTextual }?.asText()
        if (subject.isNullOrEmpty()) {
            log.warn("Cognito UserInfo answered without a subject")
            throw ApplicationException(ApiErrorCode.IDENTITY_PROVIDER_UNAVAILABLE)
        }
        return CognitoUserInfo(
            subject = subject,
            email = body.get("email")?.takeIf { it.isTextual }?.asText(),
            emailVerified = isTrue(body.get("email_verified"))
        )
    }

    /** Cognito sends `email_verified` as the string "true"; a JSON boolean is accepted too. */
    private fun isTrue(node: JsonNode?): Boolean =
        node != null && ((node.isBoolean && node.booleanValue()) || (node.isTextual && node.asText() == "true"))

    companion object {
        val TIMEOUT: Duration = Duration.ofSeconds(3)
        private val log = LoggerFactory.getLogger(CognitoUserInfoClient::class.java)
    }
}
