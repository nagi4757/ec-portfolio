package com.nagi4757.ec.api.common.security.cognito

import com.nimbusds.jwt.JWTParser
import com.sun.net.httpserver.HttpServer
import java.net.InetAddress
import java.net.InetSocketAddress
import java.nio.charset.StandardCharsets
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * A stand-in for the user pool's UserInfo endpoint, on the loopback address.
 * It answers for the subject of the bearer token (read without a signature
 * check: the API has verified the token before calling) with what the test
 * registered for it, and 401 for any other token, as Cognito does.
 *
 * Known limits: the real endpoint's answers (`email_verified` as a string, the
 * claims returned for the `openid email` scopes) are checked on the Demo.
 */
class CognitoTestUserInfo : AutoCloseable {
    /** How the endpoint answers, whatever the token. */
    enum class Failure { NONE, SERVER_ERROR, NO_ANSWER, REDIRECT, NOT_JSON }

    @Volatile
    var failure: Failure = Failure.NONE

    val requests = AtomicInteger()

    /** The last Authorization header received. */
    @Volatile
    var lastAuthorization: String? = null
        private set

    private val answers = ConcurrentHashMap<String, String>()
    private val released = CountDownLatch(1)

    private val server: HttpServer = HttpServer.create(InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0).apply {
        executor = Executors.newCachedThreadPool()
        createContext("/oauth2/userInfo") { exchange ->
            requests.incrementAndGet()
            val authorization = exchange.requestHeaders.getFirst("Authorization")
            lastAuthorization = authorization
            val subject = authorization?.removePrefix("Bearer ")
                ?.let { runCatching { JWTParser.parse(it).jwtClaimsSet.subject }.getOrNull() }
            val (status, body) = when (failure) {
                Failure.SERVER_ERROR -> 500 to "{}"
                Failure.NOT_JSON -> 200 to "<html></html>"
                Failure.REDIRECT -> {
                    exchange.responseHeaders.add("Location", "http://127.0.0.1:1/elsewhere")
                    302 to ""
                }
                Failure.NO_ANSWER -> {
                    released.await(60, TimeUnit.SECONDS)
                    500 to "{}"
                }
                Failure.NONE -> subject?.let { answers[it] }?.let { 200 to it } ?: (401 to "{\"error\":\"invalid_token\"}")
            }
            val bytes = body.toByteArray(StandardCharsets.UTF_8)
            exchange.responseHeaders.add("Content-Type", if (failure == Failure.NOT_JSON) "text/html" else "application/json")
            exchange.sendResponseHeaders(status, if (bytes.isEmpty()) -1 else bytes.size.toLong())
            if (bytes.isNotEmpty()) exchange.responseBody.use { it.write(bytes) }
            exchange.close()
        }
        start()
    }

    val uri: String = "http://127.0.0.1:${server.address.port}/oauth2/userInfo"

    /** What UserInfo says for [subject]; Cognito sends `email_verified` as a string. */
    fun answer(subject: String, email: String?, emailVerified: Any? = "true", reportedSubject: String = subject) {
        val fields = buildList {
            add("\"sub\":\"$reportedSubject\"")
            email?.let { add("\"email\":\"$it\"") }
            when (emailVerified) {
                null -> Unit
                is String -> add("\"email_verified\":\"$emailVerified\"")
                else -> add("\"email_verified\":$emailVerified")
            }
            add("\"username\":\"$subject\"")
        }
        answers[subject] = fields.joinToString(",", "{", "}")
    }

    override fun close() {
        released.countDown()
        server.stop(0)
    }
}
