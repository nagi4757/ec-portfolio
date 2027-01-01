package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.cart.application.CartTimeLimit
import com.nagi4757.ec.api.cart.domain.model.CartItem
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.cart.infra.dynamodb.DynamoDbCartRepository
import com.nagi4757.ec.api.cart.infra.dynamodb.cartDynamoDbClient
import com.nagi4757.ec.api.common.aws.AwsCalls
import com.nagi4757.ec.api.common.aws.StuckNameLookup
import com.nagi4757.ec.api.common.error.CartUnavailableException
import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.awaitility.Awaitility.await
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.BeforeAll
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.EnumSource
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import software.amazon.awssdk.services.dynamodb.DynamoDbClient
import software.amazon.awssdk.services.dynamodb.model.AttributeValue
import software.amazon.awssdk.services.dynamodb.model.QueryRequest
import software.amazon.awssdk.services.dynamodb.model.QueryResponse
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset

@Tag("integration")
@Testcontainers
class DynamoDbCartRepositoryIntegrationTest : CartRepositoryContract() {
    private val http = UnreliableHttp()
    private var now = Instant.parse("2026-12-24T01:00:00Z")
    private var nanos = 0L
    private val timeLimit = CartTimeLimit { nanos }

    private val clock = object : Clock() {
        override fun instant(): Instant = now
        override fun getZone(): ZoneId = ZoneOffset.UTC
        override fun withZone(zone: ZoneId): Clock = this
    }

    private val client = cartDynamoDbClient(dynamoDb.settings, LocalDynamoDb.CREDENTIALS, http)
    override val carts = DynamoDbCartRepository(client, LocalDynamoDb.TABLE, timeLimit, clock)

    @AfterEach
    fun close() = carts.close()

    // --- an answer is lost after the write was applied -------------------------------

    @Test
    fun `an add whose answer is lost counts once`() {
        carts.setQuantity(user, PRODUCT, 1)

        assertThat(sentWhileLosing(1) { assertThat(carts.increment(user, PRODUCT, 2)).isEqualTo(3) })
            .containsExactly(QUERY, TRANSACTION, TRANSACTION)
        assertThat(quantity()).isEqualTo(3)

        assertThat(sentWhileLosing(2) { carts.increment(user, OTHER, 2) }).containsExactly(QUERY, TRANSACTION, TRANSACTION, TRANSACTION)
        assertThat(carts.findAll(user)).containsExactly(CartItem(PRODUCT, 3), CartItem(OTHER, 2))
    }

    @Test
    fun `a subtraction whose answer is lost counts once`() {
        carts.setQuantity(user, PRODUCT, 5)

        assertThat(sentWhileLosing(1) { assertThat(carts.removeSnapshotQuantity(user, PRODUCT, 2)).isEqualTo(3) })
            .containsExactly(QUERY, TRANSACTION, TRANSACTION)
        assertThat(quantity()).isEqualTo(3)

        assertThat(sentWhileLosing(1) { assertThat(carts.removeSnapshotQuantity(user, PRODUCT, 3)).isZero() })
            .containsExactly(QUERY, TRANSACTION, TRANSACTION)
        assertThat(quantity()).isNull()
    }

    @Test
    fun `setting, removing and clearing survive a lost answer`() {
        assertThat(sentWhileLosing(1) { carts.setQuantity(user, PRODUCT, 4) }).containsExactly(TRANSACTION, TRANSACTION)
        assertThat(quantity()).isEqualTo(4)
        assertThat(sentWhileLosing(1) { carts.remove(user, PRODUCT) }).containsExactly(TRANSACTION, TRANSACTION)
        assertThat(quantity()).isNull()
        carts.setQuantity(user, PRODUCT, 4)
        assertThat(sentWhileLosing(1) { carts.clear(user) }).containsExactly(QUERY, TRANSACTION, TRANSACTION)
        assertThat(carts.findAll(user)).isEmpty()
    }

    @Test
    fun `a repeated request does not overwrite what another tab wrote in the meantime`() {
        carts.setQuantity(user, PRODUCT, 1)
        http.afterLostAnswer = { otherTab.increment(user, PRODUCT, 3) }

        sentWhileLosing(1) { carts.setQuantity(user, PRODUCT, 2) }
        assertThat(quantity()).isEqualTo(5)

        sentWhileLosing(1) { carts.remove(user, PRODUCT) }
        assertThat(quantity()).isEqualTo(3)
    }

    @Test
    fun `an add that never gets an answer fails and is not started again`() {
        val sent = sentWhileLosing(Int.MAX_VALUE) { assertUnavailable { carts.increment(user, PRODUCT, 2) } }

        assertThat(sent).containsExactly(QUERY, TRANSACTION, TRANSACTION, TRANSACTION)
        // It was applied, once. The member is told to look at the cart.
        assertThat(quantity()).isEqualTo(2)
    }

    // --- a call is released after the request gave up on it ---------------------------

    /** @property stuckIn the operation whose request gets no connection while the member waits. */
    enum class GivenUp(val stuckIn: String, val change: CartRepository.(Long) -> Unit) {
        ADD_WHILE_READING(QUERY, { increment(it, PRODUCT, 10) }),
        ADD_WHILE_WRITING(TRANSACTION, { increment(it, PRODUCT, 10) }),
        SET(TRANSACTION, { setQuantity(it, PRODUCT, 10) }),
        REMOVE(TRANSACTION, { remove(it, PRODUCT) }),
        CLEAR(TRANSACTION, { clear(it) })
    }

    @ParameterizedTest
    @EnumSource
    fun `a call the request gave up on writes nothing later, and what the member did since stays`(givenUp: GivenUp) {
        val lookup = StuckNameLookup(seconds = 30)
        val stuckHttp = StuckHttp(givenUp.stuckIn, lookup)
        otherTab.setQuantity(user, PRODUCT, 1)

        DynamoDbCartRepository(
            cartDynamoDbClient(dynamoDb.settings, LocalDynamoDb.CREDENTIALS, stuckHttp), LocalDynamoDb.TABLE, timeLimit, clock
        ).use { stuck ->
            timeLimit.share {
                nanos += Duration.ofSeconds(2).toNanos()
                assertUnavailable { givenUp.change(stuck, user) }
            }
            val call = requireNotNull(lookup.waiting) { "the request gave up before ${givenUp.stuckIn} reached the lookup" }
            otherTab.setQuantity(user, PRODUCT, 4)

            lookup.answer()
            await().until { call.stackTrace.none { it.className.startsWith(AwsCalls::class.java.name) } }
            assertThat(lookup.answered).isTrue()
        }

        assertThat(quantity()).isEqualTo(4)
    }

    // --- another tab writes between the read and the write ---------------------------

    @Test
    fun `a write that lost against another tab starts again from what is there now`() {
        carts.setQuantity(user, PRODUCT, 3)
        meanwhile(times = 1) { otherTab.increment(user, PRODUCT, 10) }
        assertThat(carts.increment(user, PRODUCT, 2)).isEqualTo(15)

        meanwhile(times = 1) { otherTab.setQuantity(user, PRODUCT, 3) }
        assertThat(carts.removeSnapshotQuantity(user, PRODUCT, 15)).isEqualTo(3)
        assertThat(quantity()).isEqualTo(3)

        meanwhile(times = 1) { otherTab.remove(user, PRODUCT) }
        assertThat(carts.increment(user, PRODUCT, 2)).isEqualTo(2)
    }

    @Test
    fun `an expired line that another tab replaced by the same quantity is not overwritten`() {
        carts.setQuantity(user, PRODUCT, 3)
        now += LIFETIME
        meanwhile(times = 1) { otherTab.increment(user, PRODUCT, 3) }

        assertThat(carts.increment(user, PRODUCT, 1)).isEqualTo(4)
    }

    @Test
    fun `five lost rounds end the request without a write`() {
        meanwhile(times = 5) { otherTab.increment(user, PRODUCT, 1) }

        val sent = sentWhileLosing(0) { assertUnavailable { carts.increment(user, PRODUCT, 100) } }

        assertThat(sent.count { it == TRANSACTION }).isEqualTo(5)
        assertThat(quantity()).isEqualTo(5)
    }

    @Test
    fun `the rounds end with the time of the request`() {
        meanwhile(times = 5) {
            otherTab.increment(user, PRODUCT, 1)
            nanos += Duration.ofMillis(1600).toNanos()
        }

        val sent = sentWhileLosing(0) { timeLimit.share { assertUnavailable { carts.increment(user, PRODUCT, 100) } } }

        assertThat(sent).containsExactly(QUERY, TRANSACTION, QUERY, TRANSACTION)
        assertThat(quantity()).isEqualTo(2)
    }

    // --- expiry -----------------------------------------------------------------------

    @Test
    fun `a line expires 30 days after its last change, not after it was last read`() {
        carts.setQuantity(user, PRODUCT, 3)
        carts.setQuantity(user, OTHER, 3)
        now += LIFETIME.minusSeconds(1)
        assertThat(carts.findAll(user)).hasSize(2)
        carts.increment(user, OTHER, 1)

        now += Duration.ofSeconds(1)

        assertThat(carts.findAll(user)).containsExactly(CartItem(OTHER, 4))
        assertThat(stored(OTHER)["expiresAt"]).isEqualTo((now.minusSeconds(1) + LIFETIME).epochSecond)
    }

    @Test
    fun `adding to an expired line that is still stored starts from zero`() {
        carts.setQuantity(user, PRODUCT, 9)
        now += LIFETIME

        assertThat(carts.increment(user, PRODUCT, 1)).isEqualTo(1)

        assertThat(carts.findAll(user)).containsExactly(CartItem(PRODUCT, 1))
        assertThat(stored(PRODUCT)["expiresAt"]).isEqualTo((now + LIFETIME).epochSecond)
    }

    @Test
    fun `subtracting a paid quantity does not extend the line`() {
        carts.setQuantity(user, PRODUCT, 5)
        val expiry = (now + LIFETIME).epochSecond
        now += Duration.ofDays(10)

        carts.removeSnapshotQuantity(user, PRODUCT, 2)

        assertThat(stored(PRODUCT)).containsEntry("quantity", 3L).containsEntry("expiresAt", expiry)
    }

    // --- many lines, and failures ------------------------------------------------------

    @Test
    fun `a cart longer than one page and one transaction is read and cleared completely`() {
        val lines = (1L..101L).map { CartItem(it, 1) }
        lines.forEach { carts.setQuantity(user, it.productId, it.quantity) }
        val pages = object : DynamoDbClient {
            override fun query(request: QueryRequest): QueryResponse = client.query(request.toBuilder().limit(40).build())
            override fun serviceName(): String = client.serviceName()
            override fun close() = Unit
        }

        assertThat(DynamoDbCartRepository(pages, LocalDynamoDb.TABLE, timeLimit, clock).findAll(user)).isEqualTo(lines)
        assertThat(sentWhileLosing(0) { carts.clear(user) }).containsExactly(QUERY, TRANSACTION, TRANSACTION)
        assertThat(carts.findAll(user)).isEmpty()
    }

    @Test
    fun `a refusal by DynamoDB is a failure of the cart, not an empty one`() {
        val missing = DynamoDbCartRepository(client, "another-table", timeLimit, clock)

        assertUnavailable { missing.findAll(user) }
        assertUnavailable { missing.increment(user, PRODUCT, 1) }
        assertUnavailable { missing.setQuantity(user, PRODUCT, 1) }
        assertUnavailable { missing.remove(user, PRODUCT) }
        assertUnavailable { missing.clear(user) }
        assertUnavailable { missing.removeSnapshotQuantity(user, PRODUCT, 1) }
    }

    private val otherTab = DynamoDbCartRepository(plain, LocalDynamoDb.TABLE, CartTimeLimit(), clock)

    private fun meanwhile(times: Int, action: () -> Unit) {
        var left = times
        http.beforeTransaction = { if (left-- > 0) action() }
    }

    private fun sentWhileLosing(answers: Int, action: () -> Unit): List<String> {
        http.sent.clear()
        http.answersToLose = answers
        action()
        http.answersToLose = 0
        return http.sent.toList()
    }

    private fun assertUnavailable(action: () -> Unit) {
        assertThatThrownBy { action() }.isInstanceOf(CartUnavailableException::class.java)
    }

    private fun stored(productId: Long): Map<String, Long> = plain.getItem {
        it.tableName(LocalDynamoDb.TABLE).consistentRead(true)
            .key(mapOf("userId" to AttributeValue.fromN("$user"), "productId" to AttributeValue.fromN("$productId")))
    }.item().mapValues { it.value.n().toLong() }

    companion object {
        private const val QUERY = "Query"
        private const val TRANSACTION = "TransactWriteItems"
        private val LIFETIME = Duration.ofDays(30)

        @Container
        @JvmField
        val dynamoDb = LocalDynamoDb()

        private val plain by lazy { dynamoDb.client() }

        @JvmStatic
        @BeforeAll
        fun createTable() = dynamoDb.createTable()
    }
}
