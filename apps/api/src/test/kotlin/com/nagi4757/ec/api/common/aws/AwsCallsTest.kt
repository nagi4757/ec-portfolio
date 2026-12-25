package com.nagi4757.ec.api.common.aws

import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.awaitility.Awaitility.await
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Test
import software.amazon.awssdk.core.exception.AbortedException
import software.amazon.awssdk.core.exception.ApiCallTimeoutException
import software.amazon.awssdk.core.exception.SdkClientException
import software.amazon.awssdk.http.ExecutableHttpRequest
import software.amazon.awssdk.http.HttpExecuteRequest
import software.amazon.awssdk.http.HttpExecuteResponse
import software.amazon.awssdk.http.SdkHttpClient
import software.amazon.awssdk.http.SdkHttpFullRequest
import software.amazon.awssdk.http.SdkHttpMethod
import software.amazon.awssdk.http.SdkHttpResponse
import software.amazon.awssdk.utils.AttributeMap
import java.net.URI
import java.time.Duration
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class AwsCallsTest {
    private val calls = AwsCalls("test")
    private val short = Duration.ofMillis(200)
    private val long = Duration.ofSeconds(10)

    @AfterEach
    fun close() = calls.close()

    @Test
    fun `the result or the failure of the call is passed on unchanged`() {
        val result = Any()
        assertThat(calls.within(long) { result }).isSameAs(result)

        val failure = SdkClientException.create("refused")
        assertThatThrownBy { calls.within<Any>(long) { throw failure } }.isSameAs(failure)
    }

    @Test
    fun `the wait ends with the limit although the call goes on, and the call is told to stop`() {
        val told = CountDownLatch(1)

        assertThatThrownBy {
            calls.within(short) {
                try {
                    CountDownLatch(1).await()
                } catch (e: InterruptedException) {
                    told.countDown()
                }
            }
        }.isInstanceOf(ApiCallTimeoutException::class.java)

        assertThat(told.await(10, TimeUnit.SECONDS)).isTrue()
        // The thread of the request is not the one that is interrupted.
        assertThat(Thread.interrupted()).isFalse()
    }

    @Test
    fun `an interrupt of the caller ends the wait and stays set`() {
        Thread.currentThread().interrupt()

        assertThatThrownBy { calls.within(long) { CountDownLatch(1).await() } }.isInstanceOf(SdkClientException::class.java)

        assertThat(Thread.interrupted()).isTrue()
    }

    @Test
    fun `while as many calls as allowed are stuck one more fails at once, and it works again when they are released`() {
        val released = CountDownLatch(1)
        repeat(AwsCalls.MAX_RUNNING) {
            assertThatThrownBy { calls.within(Duration.ofMillis(5)) { released.awaitIgnoringInterrupts(30) } }
                .isInstanceOf(ApiCallTimeoutException::class.java)
        }

        assertThatThrownBy { calls.within(long) {} }
            .isInstanceOf(SdkClientException::class.java).hasMessageContaining("50 calls are running already")

        released.countDown()
        await().ignoreExceptions().until { calls.within(long) { true } }
    }

    @Test
    fun `a call sends its body while somebody waits for it, and nothing after that`() {
        assertThat(calls.within(long) { send() }).isEqualTo(BODY)

        val released = CountDownLatch(1)
        val sent = CompletableFuture<String>()
        assertThatThrownBy {
            calls.within(short) {
                released.awaitIgnoringInterrupts(30)
                try {
                    sent.complete(send())
                } catch (e: AbortedException) {
                    sent.completeExceptionally(e)
                }
            }
        }.isInstanceOf(ApiCallTimeoutException::class.java)
        released.countDown()

        assertThatThrownBy { sent.get(10, TimeUnit.SECONDS) }.hasCauseInstanceOf(AbortedException::class.java)
        // The next call on the same thread is not affected.
        assertThat(calls.within(long) { send() }).isEqualTo(BODY)
    }

    /** What reaches the server. */
    private fun send(): String {
        val request = HttpExecuteRequest.builder()
            .request(SdkHttpFullRequest.builder().method(SdkHttpMethod.POST).uri(URI.create("http://localhost")).build())
            .contentStreamProvider { BODY.byteInputStream() }
            .build()
        val answer = OnlyWhileWaitedFor(EchoHttp).build().prepareRequest(request).call()
        return answer.httpResponse().statusText().orElseThrow()
    }

    /** Reads the body as a real client does when it is connected, and answers with it. */
    private object EchoHttp : SdkHttpClient.Builder<EchoHttp> {
        override fun buildWithDefaults(defaults: AttributeMap): SdkHttpClient = object : SdkHttpClient {
            override fun prepareRequest(request: HttpExecuteRequest) = object : ExecutableHttpRequest {
                override fun call(): HttpExecuteResponse {
                    val body = request.contentStreamProvider().orElseThrow().newStream().readAllBytes().decodeToString()
                    return HttpExecuteResponse.builder().response(SdkHttpResponse.builder().statusCode(200).statusText(body).build()).build()
                }

                override fun abort() = Unit
            }

            override fun close() = Unit
        }
    }

    private companion object {
        const val BODY = "one more"
    }
}
