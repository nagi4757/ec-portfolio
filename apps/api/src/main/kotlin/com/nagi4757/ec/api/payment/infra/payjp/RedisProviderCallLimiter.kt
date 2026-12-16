package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import org.slf4j.LoggerFactory
import org.springframework.data.redis.core.StringRedisTemplate
import org.springframework.data.redis.core.script.RedisScript
import java.time.Clock
import java.time.Duration

/**
 * Fixed windows in Valkey, shared by every API task that uses the same Valkey (on the
 * Demo, Valkey runs beside the API on each host, so a Spot / On-Demand overlap has one
 * budget per host and a host switch starts from zero): one minute per limit, and ten
 * seconds for the shared lookup budget, which counts a sixth of its per-minute value
 * per window so that no window boundary lets a whole minute's budget through at once.
 *
 * The counter and its expiry are set by one script, so a task that dies between the
 * two cannot leave a counter that never expires. The window is part of the key as
 * well: even a key without an expiry would only count its own window. Any failure to
 * read the counter refuses the call.
 *
 * While PAY.JP's `Retry-After` runs ([pause]), the same script refuses every limit.
 */
class RedisProviderCallLimiter(
    private val redis: StringRedisTemplate,
    private val limits: PayjpProperties.Limits,
    private val clock: Clock = Clock.systemUTC()
) : ProviderCallLimiter {
    private val log = LoggerFactory.getLogger(javaClass)

    override fun tryAcquire(limit: ProviderCallLimit, subject: String): Boolean {
        val windowMillis = windowMillis(limit)
        val window = clock.millis() / windowMillis
        val key = "$KEY_PREFIX:${limit.name.lowercase()}:$subject:$window"
        val count = try {
            redis.execute(COUNT_SCRIPT, listOf(key, PAUSE_KEY), (windowMillis * 2).toString())
        } catch (error: RuntimeException) {
            log.warn("Provider call limit {} could not be read ({}); the call is refused", limit, error.javaClass.simpleName)
            return false
        } ?: return false
        if (count == PAUSED) return false
        val perWindow = perWindow(limit)
        val allowed = count <= perWindow
        if (!allowed && count == perWindow + 1L) {
            // Once per subject and window, not for every refused call.
            log.warn("Provider call limit {} reached for {} in this window", limit, subject)
        }
        return allowed
    }

    override fun pause(duration: Duration) {
        val bounded = duration.coerceIn(MIN_PAUSE, MAX_PAUSE)
        try {
            redis.execute(PAUSE_SCRIPT, listOf(PAUSE_KEY), bounded.toMillis().toString())
            log.warn("PAY.JP asked to slow down; every limited call is refused for {} s", bounded.seconds)
        } catch (error: RuntimeException) {
            // Calls stay refused anyway while Valkey cannot be read.
            log.warn("The PAY.JP pause could not be stored ({})", error.javaClass.simpleName)
        }
    }

    private fun windowMillis(limit: ProviderCallLimit): Long =
        if (limit == ProviderCallLimit.PROVIDER_LOOKUP) SHORT_WINDOW_MILLIS else WINDOW_MILLIS

    private fun perWindow(limit: ProviderCallLimit): Long {
        val perMinute = limits.perMinute(limit).toLong()
        if (limit != ProviderCallLimit.PROVIDER_LOOKUP) return perMinute
        val windows = WINDOW_MILLIS / SHORT_WINDOW_MILLIS
        return (perMinute + windows - 1) / windows
    }

    private companion object {
        const val KEY_PREFIX = "ec:payjp:limit"
        const val PAUSE_KEY = "ec:payjp:pause"
        const val WINDOW_MILLIS = 60_000L
        const val SHORT_WINDOW_MILLIS = 10_000L
        const val PAUSED = -1L
        val MIN_PAUSE: Duration = Duration.ofSeconds(1)
        val MAX_PAUSE: Duration = Duration.ofMinutes(10)
        val COUNT_SCRIPT: RedisScript<Long> = RedisScript.of(
            """
            if redis.call('EXISTS', KEYS[2]) == 1 then return -1 end
            local count = redis.call('INCR', KEYS[1])
            if count == 1 then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
            return count
            """.trimIndent(),
            Long::class.java
        )

        /** Never shortens a pause already running. */
        val PAUSE_SCRIPT: RedisScript<Long> = RedisScript.of(
            """
            local left = redis.call('PTTL', KEYS[1])
            if left < tonumber(ARGV[1]) then redis.call('SET', KEYS[1], '1', 'PX', ARGV[1]) end
            return left
            """.trimIndent(),
            Long::class.java
        )
    }
}
