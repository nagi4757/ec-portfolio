package com.nagi4757.ec.api.common.aws

import software.amazon.awssdk.core.exception.AbortedException
import software.amazon.awssdk.core.exception.ApiCallTimeoutException
import software.amazon.awssdk.core.exception.SdkClientException
import software.amazon.awssdk.http.ExecutableHttpRequest
import software.amazon.awssdk.http.HttpExecuteRequest
import software.amazon.awssdk.http.SdkHttpClient
import software.amazon.awssdk.utils.AttributeMap
import java.io.FilterInputStream
import java.io.InputStream
import java.time.Duration
import java.util.concurrent.Callable
import java.util.concurrent.ExecutionException
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.SynchronousQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicBoolean

/** Whether the caller gave up on the call this thread runs. */
private val GIVEN_UP = ThreadLocal<AtomicBoolean>()

/**
 * Runs the calls of one AWS client and stops waiting for a call after a limit, whatever
 * the call is stuck in.
 *
 * The SDK ends a call by interrupting its thread, and not everything reacts to that: a
 * name lookup goes on until the resolver gives up, and the credentials endpoint of a
 * task role is read for about six seconds. So a call gets a thread of its own, and the
 * caller waits for its result only.
 *
 * A call the caller gave up on ends when whatever holds it lets go. A write that ran out
 * of time may have been applied, and a client whose late writes would do harm sends
 * nothing any more ([OnlyWhileWaitedFor]).
 *
 * Calls that are stuck pile up, so at most [MAX_RUNNING] run at a time, and one more
 * fails at once. The threads are not virtual: interrupted while it uses a socket, a
 * virtual thread closes it in the ordinary way, and the operating system goes on
 * delivering what was written. On these threads the SDK resets the connection.
 *
 * @param name of the threads.
 */
class AwsCalls(name: String) : AutoCloseable {
    private val threads = ThreadPoolExecutor(
        0, MAX_RUNNING, 30, TimeUnit.SECONDS, SynchronousQueue(), Thread.ofPlatform().daemon().name("$name-", 0).factory()
    )

    /** @throws ApiCallTimeoutException after [limit], like the SDK after its own. */
    fun <T> within(limit: Duration, call: () -> T): T {
        val givenUp = AtomicBoolean()
        val result = try {
            threads.submit(Callable {
                GIVEN_UP.set(givenUp)
                try {
                    call()
                } finally {
                    GIVEN_UP.remove()
                }
            })
        } catch (e: RejectedExecutionException) {
            throw SdkClientException.create("$MAX_RUNNING calls are running already", e)
        }
        try {
            return result.get(limit.toNanos(), TimeUnit.NANOSECONDS)
        } catch (e: ExecutionException) {
            throw e.cause ?: e
        } catch (e: TimeoutException) {
            throw ApiCallTimeoutException.create(limit.toMillis())
        } catch (e: InterruptedException) {
            Thread.currentThread().interrupt()
            throw SdkClientException.create("Interrupted while waiting for AWS", e)
        } finally {
            givenUp.set(true)
            result.cancel(true)
        }
    }

    override fun close() {
        threads.shutdownNow()
    }

    companion object {
        /** As many as the SDK's HTTP client opens connections. More could only wait for one. */
        const val MAX_RUNNING = 50
    }
}

/**
 * An HTTP client for [AwsCalls] that sends nothing for a call the caller gave up on.
 *
 * Such a call can be released seconds later, after the member was told that the cart is
 * unavailable and has changed it again. The body is read last, once there is a
 * connection to send it on, and without it the server carries out nothing.
 */
internal class OnlyWhileWaitedFor(private val http: SdkHttpClient.Builder<*>) : SdkHttpClient.Builder<OnlyWhileWaitedFor> {
    override fun buildWithDefaults(defaults: AttributeMap): SdkHttpClient {
        val client = http.buildWithDefaults(defaults)
        return object : SdkHttpClient by client {
            override fun prepareRequest(request: HttpExecuteRequest): ExecutableHttpRequest {
                val body = request.contentStreamProvider().orElse(null) ?: return client.prepareRequest(request)
                val checked = HttpExecuteRequest.builder().request(request.httpRequest()).contentStreamProvider { Body(body.newStream()) }
                request.metricCollector().ifPresent { checked.metricCollector(it) }
                return client.prepareRequest(checked.build())
            }

            // Not delegated by Kotlin, as it has a default in Java.
            override fun clientName(): String = client.clientName()
        }
    }

    private class Body(body: InputStream) : FilterInputStream(body) {
        override fun read(): Int = whileWaitedFor { super.read() }

        override fun read(target: ByteArray, offset: Int, length: Int): Int = whileWaitedFor { super.read(target, offset, length) }

        private inline fun whileWaitedFor(read: () -> Int): Int {
            if (GIVEN_UP.get()?.get() == true) throw AbortedException.create("The caller gave up on this call")
            return read()
        }
    }
}
