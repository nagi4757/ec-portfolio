package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.cart.domain.model.CartItem
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.junit.jupiter.api.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong

/** What every store of the carts has to do, run against the real servers. */
abstract class CartRepositoryContract {
    protected abstract val carts: CartRepository

    protected val user: Long = USERS.incrementAndGet()

    @Test
    fun `lines are read in the order of the products, and only the member's own`() {
        val another = USERS.incrementAndGet()
        listOf(10L, 9L, 100L).forEach { carts.setQuantity(user, it, it.toInt()) }
        carts.setQuantity(another, 9, 1)

        assertThat(carts.findAll(user)).containsExactly(CartItem(9, 9), CartItem(10, 10), CartItem(100, 100))

        carts.clear(user)
        assertThat(carts.findAll(user)).isEmpty()
        assertThat(carts.findAll(another)).containsExactly(CartItem(9, 1))
    }

    @Test
    fun `adding, setting and removing change one line`() {
        carts.setQuantity(user, OTHER, 7)

        assertThat(carts.increment(user, PRODUCT, 2)).isEqualTo(2)
        assertThat(carts.increment(user, PRODUCT, 3)).isEqualTo(5)
        assertThat(quantity()).isEqualTo(5)
        carts.setQuantity(user, PRODUCT, 4)
        assertThat(quantity()).isEqualTo(4)
        repeat(2) { carts.remove(user, PRODUCT) }

        assertThat(carts.findAll(user)).containsExactly(CartItem(OTHER, 7))
    }

    @Test
    fun `a paid quantity is subtracted only from a line that still holds it`() {
        assertThat(carts.removeSnapshotQuantity(user, PRODUCT, 3)).isZero()
        assertThat(quantity()).isNull()

        carts.setQuantity(user, PRODUCT, 5)
        assertThat(carts.removeSnapshotQuantity(user, PRODUCT, 3)).isEqualTo(2)
        assertThat(quantity()).isEqualTo(2)

        assertThat(carts.removeSnapshotQuantity(user, PRODUCT, 3)).isEqualTo(2)
        assertThat(quantity()).isEqualTo(2)

        assertThat(carts.removeSnapshotQuantity(user, PRODUCT, 2)).isZero()
        assertThat(quantity()).isNull()
    }

    @Test
    fun `two adds at the same time both count`() {
        repeat(ROUNDS) {
            carts.remove(user, PRODUCT)
            atTheSameTime({ carts.increment(user, PRODUCT, 2) }, { carts.increment(user, PRODUCT, 3) })
            assertThat(quantity()).isEqualTo(5)
        }
    }

    @Test
    fun `an add during the subtraction of a paid quantity is kept`() {
        repeat(ROUNDS) {
            carts.setQuantity(user, PRODUCT, 3)
            atTheSameTime({ carts.increment(user, PRODUCT, 2) }, { carts.removeSnapshotQuantity(user, PRODUCT, 3) })
            assertThat(quantity()).isEqualTo(2)
        }
    }

    @Test
    fun `only a positive quantity can be subtracted`() {
        carts.setQuantity(user, PRODUCT, 3)

        assertThatThrownBy { carts.removeSnapshotQuantity(user, PRODUCT, 0) }.isInstanceOf(IllegalArgumentException::class.java)
        assertThatThrownBy { carts.removeSnapshotQuantity(user, PRODUCT, -1) }.isInstanceOf(IllegalArgumentException::class.java)

        assertThat(quantity()).isEqualTo(3)
    }

    protected fun quantity(): Int? = carts.findAll(user).firstOrNull { it.productId == PRODUCT }?.quantity

    private fun atTheSameTime(vararg actions: () -> Unit) {
        val start = CountDownLatch(1)
        val threads = Executors.newFixedThreadPool(actions.size)
        try {
            val running = actions.map { action -> threads.submit { start.await(); action() } }
            start.countDown()
            running.forEach { it.get(10, TimeUnit.SECONDS) }
        } finally {
            threads.shutdownNow()
        }
    }

    protected companion object {
        const val PRODUCT = 101L
        const val OTHER = 102L
        const val ROUNDS = 30
        private val USERS = AtomicLong(1_000)
    }
}
