package com.nagi4757.ec.api.cart.application

import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.junit.jupiter.api.Test
import java.time.Duration

class CartTimeLimitTest {
    private var nanos = 0L
    private val limit = CartTimeLimit(Duration.ofSeconds(3)) { nanos }

    private fun pass(seconds: Long) {
        nanos += Duration.ofSeconds(seconds).toNanos()
    }

    @Test
    fun `calls of one request share the limit, also through a nested request`() {
        val seen = limit.share {
            pass(1)
            val outer = limit.remaining()
            val inner = limit.share {
                pass(1)
                limit.remaining()
            }
            pass(2)
            listOf(outer, inner, limit.remaining())
        }

        assertThat(seen).containsExactly(Duration.ofSeconds(2), Duration.ofSeconds(1), Duration.ofSeconds(-1))
    }

    @Test
    fun `the next request on the same thread starts anew, also after a failure`() {
        assertThatThrownBy {
            limit.share {
                pass(5)
                error("failed")
            }
        }.hasMessage("failed")

        assertThat(limit.share { limit.remaining() }).isEqualTo(Duration.ofSeconds(3))
        assertThat(limit.remaining()).isEqualTo(Duration.ofSeconds(3))
    }
}
