package com.nagi4757.ec.api.common.security.cognito

import com.nimbusds.jose.JOSEObjectType
import com.nimbusds.jose.JWSAlgorithm
import com.nimbusds.jose.JWSHeader
import com.nimbusds.jose.crypto.MACSigner
import com.nimbusds.jose.crypto.RSASSASigner
import com.nimbusds.jose.jwk.JWKSet
import com.nimbusds.jose.jwk.RSAKey
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator
import com.nimbusds.jwt.JWTClaimsSet
import com.nimbusds.jwt.PlainJWT
import com.nimbusds.jwt.SignedJWT
import com.sun.net.httpserver.HttpServer
import java.net.InetAddress
import java.net.InetSocketAddress
import java.nio.charset.StandardCharsets
import java.time.Instant
import java.util.Date
import java.util.UUID

/**
 * A stand-in for a Cognito user pool in tests: an RSA signing key, its JWKS
 * served over HTTP on the loopback address, and access tokens shaped like
 * Cognito's (claims as Cognito documents them). Nothing here talks to AWS.
 *
 * Known limits: real Cognito tokens, key rotation and the managed login and
 * SDK flows that issue them are checked only after the user pool exists.
 */
class CognitoTestTokens : AutoCloseable {
    val signingKey: RSAKey = RSAKeyGenerator(2048).keyID("test-key-1").generate()

    /** Same key ID as [signingKey], different key: a forged signature. */
    val forgedKey: RSAKey = RSAKeyGenerator(2048).keyID("test-key-1").generate()

    private val server: HttpServer = HttpServer.create(InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0).apply {
        val body = JWKSet(signingKey.toPublicJWK()).toString().toByteArray(StandardCharsets.UTF_8)
        createContext("/jwks.json") { exchange ->
            exchange.responseHeaders.add("Content-Type", "application/json")
            exchange.sendResponseHeaders(200, body.size.toLong())
            exchange.responseBody.use { it.write(body) }
        }
        start()
    }

    val jwkSetUri: String = "http://127.0.0.1:${server.address.port}/jwks.json"

    fun claims(
        subject: String = UUID.randomUUID().toString(),
        issuer: String = ISSUER,
        clientId: String? = STORE_CLIENT_ID,
        tokenUse: String = "access",
        scope: String? = "openid email",
        groups: List<String>? = null,
        expiresAt: Instant? = Instant.now().plusSeconds(3600),
        notBefore: Instant? = null,
        audience: String? = null,
        email: String? = null
    ): JWTClaimsSet =
        JWTClaimsSet.Builder()
            .issuer(issuer)
            .subject(subject)
            // Like Cognito: issued one token lifetime before it expires.
            .issueTime(Date.from((expiresAt ?: Instant.now().plusSeconds(3600)).minusSeconds(3600)))
            .jwtID(UUID.randomUUID().toString())
            .claim("token_use", tokenUse)
            .claim("auth_time", Instant.now().epochSecond)
            .claim("username", subject)
            .apply {
                clientId?.let { claim("client_id", it) }
                scope?.let { claim("scope", it) }
                groups?.let { claim("cognito:groups", it) }
                expiresAt?.let { expirationTime(Date.from(it)) }
                notBefore?.let { notBeforeTime(Date.from(it)) }
                audience?.let { audience(it) }
                email?.let { claim("email", it) }
            }
            .build()

    fun sign(claims: JWTClaimsSet, key: RSAKey = signingKey, algorithm: JWSAlgorithm = JWSAlgorithm.RS256): String =
        SignedJWT(JWSHeader.Builder(algorithm).keyID(key.keyID).build(), claims)
            .apply { sign(RSASSASigner(key)) }
            .serialize()

    /** HS256 with the given secret: what a token forged with the legacy secret looks like. */
    fun signHs256(claims: JWTClaimsSet, secret: String): String =
        SignedJWT(JWSHeader.Builder(JWSAlgorithm.HS256).type(JOSEObjectType.JWT).build(), claims)
            .apply { sign(MACSigner(secret.toByteArray(StandardCharsets.UTF_8))) }
            .serialize()

    fun unsigned(claims: JWTClaimsSet): String = PlainJWT(claims).serialize()

    override fun close() = server.stop(0)

    companion object {
        const val ISSUER = "https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_TestPool1"
        const val STORE_CLIENT_ID = "storeclient0000000000000001"
        const val ADMIN_CLIENT_ID = "adminclient0000000000000001"
    }
}
