package com.nagi4757.ec.api.checkout.application

import com.nagi4757.ec.api.cart.application.CartTimeLimit
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.common.error.CartUnavailableException
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.order.domain.model.OrderItem
import com.nagi4757.ec.api.order.domain.model.OrderStatus
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.mockito.ArgumentMatchers.anyInt
import org.mockito.ArgumentMatchers.anyLong
import org.mockito.Mockito.mock
import org.mockito.Mockito.verify
import org.mockito.Mockito.verifyNoMoreInteractions
import org.mockito.Mockito.`when`
import java.time.Duration

class CartSnapshotCleanerTest {
    private val carts = mock(CartRepository::class.java)
    private var nanos = 0L
    private val timeLimit = CartTimeLimit(Duration.ofSeconds(3)) { nanos }
    private val cleaner = CartSnapshotCleaner(carts, timeLimit)

    private val order = Order(
        id = 1, userId = USER, status = OrderStatus.PENDING, totalAmount = 600, createdAt = null,
        items = (1L..3L).map { OrderItem(it, 1, productId = it, name = "p$it", price = 100, quantity = 2, lineAmount = 200) }
    )

    @Test
    fun `an unavailable store ends the cleanup at once and fails nothing`() {
        `when`(carts.removeSnapshotQuantity(USER, 1, 2)).thenThrow(CartUnavailableException())

        cleaner.removeReservedLines(order)

        verify(carts).removeSnapshotQuantity(USER, 1, 2)
        verifyNoMoreInteractions(carts)
    }

    @Test
    fun `any other failure of a line leaves the other lines to be cleaned`() {
        `when`(carts.removeSnapshotQuantity(USER, 1, 2)).thenThrow(IllegalStateException("one line"))

        cleaner.removeReservedLines(order)

        (1L..3L).forEach { verify(carts).removeSnapshotQuantity(USER, it, 2) }
    }

    @Test
    fun `all lines share one time limit`() {
        val left = mutableListOf<Duration>()
        `when`(carts.removeSnapshotQuantity(anyLong(), anyLong(), anyInt()))
            .thenAnswer {
                left += timeLimit.remaining()
                nanos += Duration.ofSeconds(1).toNanos()
                0
            }

        cleaner.removeReservedLines(order)

        assertThat(left).containsExactly(Duration.ofSeconds(3), Duration.ofSeconds(2), Duration.ofSeconds(1))
    }

    private companion object {
        const val USER = 7L
    }
}
