package com.nagi4757.ec.api.cart.infra.dynamodb

import com.nagi4757.ec.api.cart.application.CartTimeLimit
import com.nagi4757.ec.api.cart.domain.model.CartItem
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.common.aws.AwsCalls
import com.nagi4757.ec.api.common.error.CartUnavailableException
import org.slf4j.LoggerFactory
import software.amazon.awssdk.awscore.AwsRequestOverrideConfiguration
import software.amazon.awssdk.awscore.exception.AwsServiceException
import software.amazon.awssdk.core.exception.SdkException
import software.amazon.awssdk.services.dynamodb.DynamoDbClient
import software.amazon.awssdk.services.dynamodb.model.AttributeValue
import software.amazon.awssdk.services.dynamodb.model.TransactWriteItem
import software.amazon.awssdk.services.dynamodb.model.TransactionCanceledException
import java.time.Clock
import java.time.Duration
import java.util.UUID

/**
 * Carts in DynamoDB, one item per member and product. The role needs `dynamodb:Query`,
 * `dynamodb:PutItem` and `dynamodb:DeleteItem` on the table.
 *
 * The SDK repeats a request whose answer was lost, and by then another tab may have
 * changed the line. So every change is a transaction with a token: DynamoDB answers a
 * repeated one without applying it a second time (for 10 minutes).
 *
 * Adding and subtracting depend on the quantity that is there, so `UpdateItem` with
 * `ADD` is not used. They read the line, decide, and write the result on the condition
 * that the line is still the one that was read.
 *
 * A write that lost against another one is known not to have happened and starts again
 * from the read. Any other failure ends the request with [CartUnavailableException]: the
 * write may have happened, and reading again to add again could add twice.
 *
 * A line expires [LIFETIME] after its last change. DynamoDB deletes expired items days
 * later, so reading and adding check the time themselves.
 */
class DynamoDbCartRepository(
    private val client: DynamoDbClient,
    private val table: String,
    private val timeLimit: CartTimeLimit,
    private val clock: Clock = Clock.systemUTC()
) : CartRepository, AutoCloseable {
    private val log = LoggerFactory.getLogger(javaClass)
    private val calls = AwsCalls("cart-dynamodb")

    override fun findAll(userId: Long): List<CartItem> =
        calling("read") {
            query(userId).mapNotNull { item ->
                item.line()?.takeIf { it.quantity > 0 && !it.expired() }?.let { CartItem(item.number(PRODUCT_ID), it.quantity) }
            }
        }

    override fun increment(userId: Long, productId: Long, quantity: Int): Int =
        calling("add") {
            val held = heldLine(userId, productId)
            val total = (held?.takeUnless { it.expired() }?.quantity ?: 0) + quantity
            applyOnce(put(userId, productId, Line(total, newExpiry()), still(held)))
            total
        }

    override fun setQuantity(userId: Long, productId: Long, quantity: Int) {
        calling("set quantity") { applyOnce(put(userId, productId, Line(quantity, newExpiry()))) }
    }

    override fun remove(userId: Long, productId: Long) {
        calling("remove") { applyOnce(delete(userId, productId)) }
    }

    override fun clear(userId: Long) {
        calling("clear") {
            query(userId).chunked(MAX_ACTIONS).forEach { items ->
                applyOnce(*items.map { delete(userId, it.number(PRODUCT_ID)) }.toTypedArray())
            }
        }
    }

    override fun removeSnapshotQuantity(userId: Long, productId: Long, quantity: Int): Int {
        require(quantity > 0) { "Snapshot quantity must be positive" }
        return calling("subtract") {
            val held = heldLine(userId, productId) ?: return@calling 0
            val left = held.quantity - quantity
            when {
                left < 0 -> held.quantity
                left == 0 -> 0.also { applyOnce(delete(userId, productId, still(held))) }
                else -> left.also { applyOnce(put(userId, productId, held.copy(quantity = left), still(held))) }
            }
        }
    }

    override fun close() {
        calls.close()
        client.close()
    }

    /** @property expiresAt epoch seconds, the format DynamoDB's own expiry reads. */
    private data class Line(val quantity: Int, val expiresAt: Long)

    private fun Line.expired(): Boolean = expiresAt <= clock.instant().epochSecond

    private fun newExpiry(): Long = clock.instant().plus(LIFETIME).epochSecond

    private fun heldLine(userId: Long, productId: Long): Line? = query(userId, productId).firstOrNull()?.line()

    /** The member's items, or the one of [productId], as of the last completed write. */
    private fun query(userId: Long, productId: Long? = null): List<Map<String, AttributeValue>> {
        val names = mutableMapOf("#userId" to USER_ID)
        val values = mutableMapOf(":userId" to number(userId))
        if (productId != null) {
            names["#productId"] = PRODUCT_ID
            values[":productId"] = number(productId)
        }
        val condition = names.keys.joinToString(" AND ") { "$it = ${it.replace('#', ':')}" }

        val items = mutableListOf<Map<String, AttributeValue>>()
        var next: Map<String, AttributeValue>? = null
        do {
            val start = next
            val page = inTime { limit ->
                client.query {
                    it.tableName(table).consistentRead(true).exclusiveStartKey(start)
                        .keyConditionExpression(condition).expressionAttributeNames(names).expressionAttributeValues(values)
                        .overrideConfiguration(limit)
                }
            }
            items += page.items()
            next = page.lastEvaluatedKey().takeIf { it.isNotEmpty() }
        } while (next != null)
        return items
    }

    private fun put(userId: Long, productId: Long, line: Line, condition: Condition? = null): TransactWriteItem =
        TransactWriteItem.builder().put {
            it.tableName(table).item(itemOf(userId, productId, line))
                .conditionExpression(condition?.expression)
                .expressionAttributeNames(condition?.names).expressionAttributeValues(condition?.values)
        }.build()

    private fun delete(userId: Long, productId: Long, condition: Condition? = null): TransactWriteItem =
        TransactWriteItem.builder().delete {
            it.tableName(table).key(keyOf(userId, productId))
                .conditionExpression(condition?.expression)
                .expressionAttributeNames(condition?.names).expressionAttributeValues(condition?.values)
        }.build()

    private class Condition(val expression: String, val names: Map<String, String>, val values: Map<String, AttributeValue>?)

    /** The item is still the [held] line, or still absent. */
    private fun still(held: Line?): Condition =
        if (held == null) {
            Condition("attribute_not_exists(#userId)", mapOf("#userId" to USER_ID), values = null)
        } else {
            Condition(
                "#quantity = :quantity AND #expiresAt = :expiresAt",
                mapOf("#quantity" to QUANTITY, "#expiresAt" to EXPIRES_AT),
                mapOf(":quantity" to number(held.quantity), ":expiresAt" to number(held.expiresAt))
            )
        }

    /** One transaction with one token, which stays the same when the SDK sends it again. */
    private fun applyOnce(vararg actions: TransactWriteItem) {
        val token = UUID.randomUUID().toString()
        inTime { limit ->
            client.transactWriteItems { it.transactItems(*actions).clientRequestToken(token).overrideConfiguration(limit) }
        }
    }

    /**
     * One call to DynamoDB. It may use what is left of the request's time and at most
     * [CALL_LIMIT]; the SDK gets the same limit, so it stops trying as well.
     */
    private fun <T> inTime(call: (AwsRequestOverrideConfiguration) -> T): T {
        val left = minOf(timeLimit.remaining(), CALL_LIMIT)
        if (left <= Duration.ZERO) throw TimeLimitPassed()
        val limit = AwsRequestOverrideConfiguration.builder().apiCallTimeout(left).build()
        return calls.within(left) { call(limit) }
    }

    private class TimeLimitPassed : RuntimeException()

    /** Runs [block], again when another write came first, and turns every failure into [CartUnavailableException]. */
    private fun <T> calling(operation: String, block: () -> T): T {
        val reason = try {
            repeat(MAX_ROUNDS) {
                try {
                    return block()
                } catch (e: SdkException) {
                    if (!e.lostAgainstAnotherWrite()) throw e
                }
            }
            "other writes came first $MAX_ROUNDS times"
        } catch (e: TimeLimitPassed) {
            "no time left"
        } catch (e: SdkException) {
            // Not the exception itself: AWS messages can name the account and the role.
            (e as? AwsServiceException)?.awsErrorDetails()?.errorCode() ?: e.javaClass.simpleName
        }
        log.warn("Cart storage: {} failed: {}", operation, reason)
        throw CartUnavailableException()
    }

    private fun SdkException.lostAgainstAnotherWrite(): Boolean {
        val reasons = (this as? TransactionCanceledException)?.cancellationReasons()?.map { it.code() } ?: return false
        return LOST.containsAll(reasons) && reasons.any { it != NOT_THE_CAUSE }
    }

    private companion object {
        const val USER_ID = "userId"
        const val PRODUCT_ID = "productId"
        const val QUANTITY = "quantity"
        const val EXPIRES_AT = "expiresAt"
        val LIFETIME: Duration = Duration.ofDays(30)
        const val MAX_ROUNDS = 5

        /** DynamoDB's limit for one transaction. */
        const val MAX_ACTIONS = 100

        /** The reason DynamoDB gives for the actions of a cancelled transaction that did not cause it. */
        const val NOT_THE_CAUSE = "None"
        val LOST = setOf("ConditionalCheckFailed", "TransactionConflict", NOT_THE_CAUSE)

        fun number(value: Number): AttributeValue = AttributeValue.fromN(value.toString())

        fun keyOf(userId: Long, productId: Long): Map<String, AttributeValue> =
            mapOf(USER_ID to number(userId), PRODUCT_ID to number(productId))

        fun itemOf(userId: Long, productId: Long, line: Line): Map<String, AttributeValue> =
            keyOf(userId, productId) + mapOf(QUANTITY to number(line.quantity), EXPIRES_AT to number(line.expiresAt))

        fun Map<String, AttributeValue>.number(name: String): Long = getValue(name).n().toLong()

        /** Null for an item the API did not write; it is not shown, and the member can still remove it. */
        fun Map<String, AttributeValue>.line(): Line? {
            val quantity = get(QUANTITY)?.n()?.toIntOrNull() ?: return null
            val expiresAt = get(EXPIRES_AT)?.n()?.toLongOrNull() ?: return null
            return Line(quantity, expiresAt)
        }
    }
}
