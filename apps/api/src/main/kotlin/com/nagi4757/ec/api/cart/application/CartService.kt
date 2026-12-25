package com.nagi4757.ec.api.cart.application

import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.InsufficientStockException
import com.nagi4757.ec.api.common.error.InvalidCartQuantityException
import com.nagi4757.ec.api.common.error.ProductNotAvailableException
import com.nagi4757.ec.api.common.error.ResourceNotFoundException
import com.nagi4757.ec.api.product.application.ProductService
import com.nagi4757.ec.api.product.domain.model.Product
import org.springframework.stereotype.Service

/**
 * No transaction spans these methods: they write nothing to the database, and one would
 * hold a database connection while the cart's store is slow to answer.
 */
@Service
class CartService(
    private val cartRepository: CartRepository,
    private val productService: ProductService,
    private val timeLimit: CartTimeLimit
) {
    fun getCart(userId: Long): CartView = timeLimit.share {
        val cartItems = cartRepository.findAll(userId)
        if (cartItems.isEmpty()) return@share CartView(emptyList(), 0, 0L)

        val productsById = productService.getByIds(cartItems.map { it.productId }.distinct())
            .associateBy { requireNotNull(it.id) { "Persisted product id is required" } }
        val items = cartItems.mapNotNull { item ->
            val product = productsById[item.productId] ?: return@mapNotNull null
            CartLine(
                productId = item.productId,
                name = product.name,
                price = product.price,
                stockQuantity = product.stockQuantity,
                imageUrl = product.imageUrl,
                quantity = item.quantity,
                lineAmount = product.price * item.quantity,
                available = product.active
            )
        }

        CartView(
            items = items,
            totalQuantity = items.sumOf { it.quantity },
            totalAmount = items.sumOf { it.lineAmount }
        )
    }

    fun addItem(userId: Long, productId: Long, quantity: Int): CartView = timeLimit.share {
        if (quantity <= 0) throw InvalidCartQuantityException()
        val product = getRequiredProduct(productId)
        ensureAvailable(product)
        val currentQuantity = cartRepository.findAll(userId)
            .firstOrNull { it.productId == productId }
            ?.quantity
            ?: 0
        ensureStockAvailable(product, currentQuantity.toLong() + quantity)
        cartRepository.increment(userId, productId, quantity)
        getCart(userId)
    }

    fun updateItem(userId: Long, productId: Long, quantity: Int): CartView = timeLimit.share {
        val product = getRequiredProduct(productId)
        if (quantity <= 0) {
            cartRepository.remove(userId, productId)
        } else {
            ensureAvailable(product)
            ensureStockAvailable(product, quantity.toLong())
            cartRepository.setQuantity(userId, productId, quantity)
        }
        getCart(userId)
    }

    fun removeItem(userId: Long, productId: Long): CartView = timeLimit.share {
        cartRepository.remove(userId, productId)
        getCart(userId)
    }

    fun clear(userId: Long): CartView = timeLimit.share {
        cartRepository.clear(userId)
        CartView(emptyList(), 0, 0L)
    }

    private fun getRequiredProduct(productId: Long): Product =
        productService.get(productId)
            ?: throw ResourceNotFoundException(ApiErrorCode.PRODUCT_NOT_FOUND)

    private fun ensureStockAvailable(product: Product, requestedQuantity: Long) {
        if (requestedQuantity > product.stockQuantity.toLong()) {
            throw InsufficientStockException()
        }
    }

    private fun ensureAvailable(product: Product) {
        if (!product.active) {
            throw ProductNotAvailableException()
        }
    }
}

data class CartLine(
    val productId: Long,
    val name: String,
    val price: Long,
    val stockQuantity: Int,
    val imageUrl: String?,
    val quantity: Int,
    val lineAmount: Long,
    val available: Boolean
)

data class CartView(
    val items: List<CartLine>,
    val totalQuantity: Int,
    val totalAmount: Long
)
