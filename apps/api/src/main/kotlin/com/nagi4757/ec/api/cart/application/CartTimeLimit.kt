package com.nagi4757.ec.api.cart.application

import java.time.Duration

/**
 * One time limit for everything a cart request does, and one for a cleanup after a
 * payment.
 *
 * A request makes several storage calls, some of them repeatedly, so a limit per call
 * would let them add up. The end is kept per thread, so the repository's interface
 * stays free of it: only a store that calls a remote service asks for the time left.
 */
class CartTimeLimit(
    private val total: Duration = Duration.ofSeconds(3),
    private val nanoTime: () -> Long = System::nanoTime
) {
    private val end = ThreadLocal<Long>()

    /** Runs [block] under one limit. Inside another [share], the outer limit keeps counting. */
    fun <T> share(block: () -> T): T {
        if (end.get() != null) return block()
        end.set(nanoTime() + total.toNanos())
        try {
            return block()
        } finally {
            end.remove()
        }
    }

    /** What is left of the limit, zero or negative once it has passed; the whole of it outside [share]. */
    fun remaining(): Duration = end.get()?.let { Duration.ofNanos(it - nanoTime()) } ?: total
}
