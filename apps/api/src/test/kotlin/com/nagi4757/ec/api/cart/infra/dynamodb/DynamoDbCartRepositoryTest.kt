package com.nagi4757.ec.api.cart.infra.dynamodb

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.ObjectMapper
import com.nagi4757.ec.api.cart.CartProperties
import com.nagi4757.ec.api.cart.application.CartTimeLimit
import com.nagi4757.ec.api.common.aws.StuckNameLookup
import com.nagi4757.ec.api.common.aws.awaitIgnoringInterrupts
import com.nagi4757.ec.api.common.aws.withSilentTaskRole
import com.nagi4757.ec.api.common.error.CartUnavailableException
import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.extension.ExtendWith
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.ValueSource
import org.springframework.boot.test.system.CapturedOutput
import org.springframework.boot.test.system.OutputCaptureExtension
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider
import software.amazon.awssdk.http.AbortableInputStream
import software.amazon.awssdk.http.ExecutableHttpRequest
import software.amazon.awssdk.http.HttpExecuteRequest
import software.amazon.awssdk.http.HttpExecuteResponse
import software.amazon.awssdk.http.SdkHttpClient
import software.amazon.awssdk.http.SdkHttpResponse
import software.amazon.awssdk.utils.AttributeMap
import java.time.Duration
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.system.measureTimeMillis

/**
 * Answers of DynamoDB that the local one never gives: conflicts with a running
 * transaction, throttling, internal errors and refused permissions.
 */
@ExtendWith(OutputCaptureExtension::class)
class DynamoDbCartRepositoryTest {
    private val http = ScriptedHttp()
    private var nanos = 0L
    private val timeLimit = CartTimeLimit { nanos }
    private val settings = CartProperties.DynamoDbSettings(table = "cart-test", region = "ap-northeast-1")
    private val credentials = StaticCredentialsProvider.create(AwsBasicCredentials.create("key", "secret"))
    private val carts = DynamoDbCartRepository(cartDynamoDbClient(settings, credentials, http), settings.table, timeLimit)

    @Test
    fun `a repeated request carries the same token, a new round another one`() {
        http.answers(LINE_OF_3, INTERNAL_ERROR, cancelled("ConditionalCheckFailed"), LINE_OF_3, DONE)

        assertThat(carts.increment(7, 101, 2)).isEqualTo(5)

        assertThat(http.operations).containsExactly("Query", TRANSACTION, TRANSACTION, "Query", TRANSACTION)
        val tokens = http.requests.filter { it.has("ClientRequestToken") }.map { it["ClientRequestToken"].textValue() }
        assertThat(tokens[1]).isEqualTo(tokens[0])
        assertThat(tokens[2]).isNotEqualTo(tokens[0])
    }

    @Test
    fun `a conflict with a running transaction starts the change again`() {
        http.answers(LINE_OF_3, cancelled("TransactionConflict"), LINE_OF_3, DONE)
        assertThat(carts.removeSnapshotQuantity(7, 101, 3)).isZero()

        http.answers(cancelled("TransactionConflict"), DONE, cancelled("TransactionConflict"), DONE)
        carts.setQuantity(7, 101, 1)
        carts.remove(7, 101)

        assertThat(http.operations).containsExactly("Query", TRANSACTION, "Query", TRANSACTION, *Array(4) { TRANSACTION })
    }

    @ParameterizedTest
    @ValueSource(strings = ["ValidationError", "ItemCollectionSizeLimitExceeded", "None"])
    fun `a transaction cancelled for another reason is a failure`(reason: String) {
        http.answers(LINE_OF_3, cancelled(reason))

        assertThatThrownBy { carts.increment(7, 101, 2) }.isInstanceOf(CartUnavailableException::class.java)

        assertThat(http.operations).containsExactly("Query", TRANSACTION)
    }

    @Test
    fun `a refused permission is a failure, and neither the member nor the log learns the role`(output: CapturedOutput) {
        http.answers(error("AccessDeniedException", "User: arn:aws:sts::000000000000:assumed-role/hidden-role is not authorized"))

        assertThatThrownBy { carts.findAll(7) }.isInstanceOf(CartUnavailableException::class.java)
            .hasMessage("The cart is unavailable; check it again later").hasNoCause()

        assertThat(output).contains("Cart storage: read failed: AccessDeniedException").doesNotContain("hidden-role")
    }

    @Test
    fun `a call gets no more time than the request has left`() {
        http.answers(NO_ANSWER, NO_ANSWER, NO_ANSWER)

        val millis = timeLimit.share {
            nanos += Duration.ofMillis(2_800).toNanos()
            measureTimeMillis { assertThatThrownBy { carts.findAll(7) }.isInstanceOf(CartUnavailableException::class.java) }
        }

        // 200 ms were left. One attempt alone may take 700 ms, a whole call 2 seconds.
        assertThat(millis).isLessThan(650)
        assertThat(http.operations).containsExactly("Query")
        assertThat(Thread.interrupted()).isFalse()
    }

    @Test
    fun `the wait for credentials that never come ends with the request`() {
        withSilentTaskRole { taskRole ->
            val carts = DynamoDbCartRepository(cartDynamoDbClient(settings, taskRole, http), settings.table, timeLimit)

            val millis = timeLimit.share {
                nanos += Duration.ofMillis(2_800).toNanos()
                measureTimeMillis { assertThatThrownBy { carts.findAll(7) }.isInstanceOf(CartUnavailableException::class.java) }
            }

            // The SDK alone waits for about six seconds here.
            assertThat(millis).isLessThan(650)
            assertThat(http.operations).isEmpty()
        }
    }

    @Test
    fun `a name lookup that gets no answer ends with the request, and a write is not started again`() {
        val carts = DynamoDbCartRepository(cartDynamoDbClient(settings, credentials, StuckNameLookup().http()), settings.table, timeLimit)
        val requests = listOf({ carts.findAll(7) }, { carts.increment(7, 101, 1) }, { carts.setQuantity(7, 101, 1) }, { carts.remove(7, 101) })

        requests.forEach { request ->
            val millis = timeLimit.share {
                nanos += Duration.ofMillis(2_800).toNanos()
                measureTimeMillis { assertThatThrownBy { request() }.isInstanceOf(CartUnavailableException::class.java) }
            }

            // The lookup alone takes five seconds.
            assertThat(millis).isLessThan(650)
        }
    }

    @Test
    fun `a write the request gave up on is not sent when it gets its connection later`() {
        val connected = CountDownLatch(1)
        http.answers(DONE)
        // The interrupt is lost on the way. By its mark alone the SDK would notice that it has to stop.
        http.untilConnected = {
            connected.awaitIgnoringInterrupts(30)
            Thread.interrupted()
        }

        timeLimit.share {
            nanos += Duration.ofMillis(2_800).toNanos()
            assertThatThrownBy { carts.setQuantity(7, 101, 1) }.isInstanceOf(CartUnavailableException::class.java)
        }
        connected.countDown()

        assertThat(http.ended.await(10, TimeUnit.SECONDS)).isTrue()
        assertThat(http.requests).isEmpty()
    }

    @Test
    fun `reads see the last write`() {
        http.answers(LINE_OF_3, LINE_OF_3, DONE)

        carts.findAll(7)
        carts.increment(7, 101, 1)

        assertThat(http.requests.filter { it.has("KeyConditionExpression") }).hasSize(2)
            .allSatisfy { assertThat(it["ConsistentRead"].booleanValue()).isTrue() }
    }

    @Test
    fun `internal errors are repeated three times at most`() {
        http.answers(INTERNAL_ERROR, INTERNAL_ERROR, INTERNAL_ERROR, LINE_OF_3)

        assertThatThrownBy { carts.findAll(7) }.isInstanceOf(CartUnavailableException::class.java)

        assertThat(http.operations).containsExactly("Query", "Query", "Query")
    }

    private data class Answer(val status: Int, val body: String)

    private class ScriptedHttp : SdkHttpClient, SdkHttpClient.Builder<ScriptedHttp> {
        val operations = mutableListOf<String>()
        val requests = mutableListOf<JsonNode>()
        private val answers = ArrayDeque<Answer>()

        /** What a request waits for before its body is read. */
        @Volatile
        var untilConnected: () -> Unit = {}

        /** Open until the first request is over. */
        val ended = CountDownLatch(1)

        fun answers(vararg next: Answer) {
            answers += next
        }

        override fun buildWithDefaults(defaults: AttributeMap): SdkHttpClient = this

        override fun prepareRequest(request: HttpExecuteRequest) = object : ExecutableHttpRequest {
            override fun call(): HttpExecuteResponse = try {
                untilConnected()
                answer()
            } finally {
                ended.countDown()
            }

            private fun answer(): HttpExecuteResponse {
                operations += request.httpRequest().firstMatchingHeader("X-Amz-Target").orElseThrow().substringAfter('.')
                requests.add(JSON.readTree(request.contentStreamProvider().orElseThrow().newStream()))
                val answer = answers.removeFirst()
                if (answer == NO_ANSWER) Thread.sleep(5_000)
                return HttpExecuteResponse.builder()
                    .response(SdkHttpResponse.builder().statusCode(answer.status).build())
                    .responseBody(AbortableInputStream.create(answer.body.byteInputStream()))
                    .build()
            }

            override fun abort() = Unit
        }

        override fun close() = Unit
    }

    private companion object {
        const val TRANSACTION = "TransactWriteItems"
        val JSON = ObjectMapper()

        val DONE = Answer(200, "{}")
        val NO_ANSWER = Answer(0, "")
        val LINE_OF_3 = Answer(
            200, """{"Items":[{"userId":{"N":"7"},"productId":{"N":"101"},"quantity":{"N":"3"},"expiresAt":{"N":"9999999999"}}]}"""
        )
        val INTERNAL_ERROR = Answer(500, """{"__type":"com.amazonaws.dynamodb.v20120810#InternalServerError"}""")

        fun error(type: String, message: String) =
            Answer(400, """{"__type":"com.amazonaws.dynamodb.v20120810#$type","message":"$message"}""")

        fun cancelled(reason: String) = Answer(
            400,
            """{"__type":"com.amazonaws.dynamodb.v20120810#TransactionCanceledException",""" +
                """"Message":"Transaction cancelled [$reason]","CancellationReasons":[{"Code":"$reason"}]}"""
        )
    }
}
