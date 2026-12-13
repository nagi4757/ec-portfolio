package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import org.slf4j.LoggerFactory
import org.springframework.data.redis.core.StringRedisTemplate
import org.springframework.data.redis.core.script.RedisScript
import java.time.Clock

/**
 * Fixed one-minute windows in Valkey, shared by every API task.
 *
 * The counter and its expiry are set by one script, so a task that dies between the
 * two cannot leave a counter that never expires. The window is part of the key as
 * well: even a key without an expiry would only count its own minute. Any failure to
 * read the counter refuses the call.
 */
class RedisProviderCallLimiter(
    private val redis: StringRedisTemplate,
    private val limits: PayjpProperties.Limits,
    private val clock: Clock = Clock.systemUTC()
) : ProviderCallLimiter {
    private val log = LoggerFactory.getLogger(javaClass)

    override fun tryAcquire(limit: ProviderCallLimit, subject: String): Boolean {
        val window = clock.millis() / WINDOW_MILLIS
        val key = "$KEY_PREFIX:${limit.name.lowercase()}:$subject:$window"
        val count = try {
            redis.execute(COUNT_SCRIPT, listOf(key), (WINDOW_MILLIS * 2).toString())
        } catch (error: RuntimeException) {
            log.warn("Provider call limit {} could not be read ({}); the call is refused", limit, error.javaClass.simpleName)
            return false
        } ?: return false
        val allowed = count <= limits.perMinute(limit)
        if (!allowed && count == limits.perMinute(limit) + 1L) {
            // Once per subject and window, not for every refused call.
            log.warn("Provider call limit {} reached for {} in this minute", limit, subject)
        }
        return allowed
    }

    private companion object {
        const val KEY_PREFIX = "ec:payjp:limit"
        const val WINDOW_MILLIS = 60_000L
        val COUNT_SCRIPT: RedisScript<Long> = RedisScript.of(
            """
            local count = redis.call('INCR', KEYS[1])
            if count == 1 then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
            return count
            """.trimIndent(),
            Long::class.java
        )
    }
}
