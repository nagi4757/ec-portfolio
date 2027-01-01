package com.nagi4757.ec.api.common.aws

import org.apache.hc.client5.http.DnsResolver
import software.amazon.awssdk.http.apache5.Apache5HttpClient
import java.net.InetAddress
import java.net.UnknownHostException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * A name lookup that does not answer and, like the JVM's own, ignores an interrupt. It
 * goes on with [answer], or fails after [seconds].
 */
class StuckNameLookup(private val seconds: Long = 5) : DnsResolver {
    private val answer = CountDownLatch(1)

    /** The thread that waits, or waited, for the lookup. */
    @Volatile
    var waiting: Thread? = null
        private set

    /** Whether a lookup went on with [answer], so that its call could connect. */
    @Volatile
    var answered = false
        private set

    fun http(): Apache5HttpClient.Builder = Apache5HttpClient.builder().dnsResolver(this)

    fun answer() = answer.countDown()

    override fun resolve(host: String): Array<InetAddress> {
        waiting = Thread.currentThread()
        if (!answer.awaitIgnoringInterrupts(seconds)) throw UnknownHostException(host)
        answered = true
        return InetAddress.getAllByName(host)
    }

    override fun resolveCanonicalHostname(host: String): String = host
}

/** Waits like something the JVM cannot interrupt. The thread stays marked as interrupted. */
fun CountDownLatch.awaitIgnoringInterrupts(seconds: Long): Boolean {
    val end = System.nanoTime() + TimeUnit.SECONDS.toNanos(seconds)
    var interrupted = false
    try {
        while (true) {
            try {
                return await(end - System.nanoTime(), TimeUnit.NANOSECONDS)
            } catch (e: InterruptedException) {
                interrupted = true
            }
        }
    } finally {
        if (interrupted) Thread.currentThread().interrupt()
    }
}
