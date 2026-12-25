package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.cart.application.CartService
import com.nagi4757.ec.api.cart.domain.model.CartItem
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.checkout.application.CheckoutCommand
import com.nagi4757.ec.api.checkout.application.CheckoutCoordinator
import com.nagi4757.ec.api.checkout.application.CheckoutFinalizeService
import com.nagi4757.ec.api.checkout.application.CheckoutOutcome
import com.nagi4757.ec.api.checkout.application.CheckoutReservationService
import com.nagi4757.ec.api.checkout.application.PaymentResultService
import com.nagi4757.ec.api.checkout.application.ReserveOutcome
import com.nagi4757.ec.api.common.error.ApiErrorCode
import com.nagi4757.ec.api.common.error.ApplicationException
import com.nagi4757.ec.api.common.logging.CorrelationIdContext
import com.nagi4757.ec.api.order.application.OrderService
import com.nagi4757.ec.api.order.application.query.OrderQueryRepository
import com.nagi4757.ec.api.order.domain.model.Order
import com.nagi4757.ec.api.order.domain.model.OrderItem
import com.nagi4757.ec.api.order.domain.model.OrderStatus
import com.nagi4757.ec.api.order.domain.model.ShippingAddress
import com.nagi4757.ec.api.order.domain.repository.OrderRepository
import com.nagi4757.ec.api.payment.application.ChargePaymentRequest
import com.nagi4757.ec.api.payment.application.ChargePaymentResult
import com.nagi4757.ec.api.payment.application.ChargePaymentStatus
import com.nagi4757.ec.api.payment.application.PaymentRequestFingerprint
import com.nagi4757.ec.api.payment.domain.model.PaymentAttemptStatus
import com.nagi4757.ec.api.payment.domain.repository.PaymentAttemptRepository
import com.nagi4757.ec.api.product.domain.model.Product
import com.nagi4757.ec.api.product.domain.repository.ProductFieldChanges
import com.nagi4757.ec.api.product.domain.repository.ProductRepository
import com.nagi4757.ec.api.product.domain.repository.ProductSearchCondition
import org.assertj.core.api.Assertions.assertThat
import org.flywaydb.core.Flyway
import org.flywaydb.core.api.MigrationVersion
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.actuate.health.HealthContributorRegistry
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.dao.DataIntegrityViolationException
import org.springframework.dao.DuplicateKeyException
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.jdbc.datasource.DriverManagerDataSource
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.get
import org.springframework.test.web.servlet.post
import org.springframework.transaction.annotation.Transactional
import org.testcontainers.containers.GenericContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.ThreadLocalRandom
import java.util.concurrent.TimeUnit

@Tag("integration")
@Testcontainers
@SpringBootTest
@ActiveProfiles("integration-test")
@AutoConfigureMockMvc
class InfrastructureIntegrationTest @Autowired constructor(
    private val flyway: Flyway,
    private val jdbcTemplate: JdbcTemplate,
    private val productRepository: ProductRepository,
    private val orderRepository: OrderRepository,
    private val orderQueryRepository: OrderQueryRepository,
    private val paymentAttemptRepository: PaymentAttemptRepository,
    private val cartRepository: CartRepository,
    private val cartService: CartService,
    private val orderService: OrderService,
    private val checkoutCoordinator: CheckoutCoordinator,
    private val checkoutReservationService: CheckoutReservationService,
    private val paymentResultService: PaymentResultService,
    private val checkoutFinalizeService: CheckoutFinalizeService,
    private val healthContributorRegistry: HealthContributorRegistry,
    private val mockMvc: MockMvc
) {

    /**
     * Creates an order the only way the application allows: by paying for the cart.
     * Orders cannot be created without a payment any more, so every test that needs
     * one goes through checkout.
     */
    private fun checkout(
        userId: Long,
        paymentMethodId: String = "mock:success"
    ) = checkoutCoordinator.checkout(
        CheckoutCommand(
            userId = userId,
            shippingAddress = shippingAddress(),
            paymentMethodId = paymentMethodId,
            idempotencyKey = "integration-${UUID.randomUUID()}"
        )
    )

    @Test
    fun `reports actual database and redis readiness without exposing infrastructure details`() {
        assertThat(healthContributorRegistry.getContributor("db")).isNotNull()
        assertThat(healthContributorRegistry.getContributor("redis")).isNotNull()

        listOf(
            "/actuator/health",
            "/actuator/health/liveness",
            "/actuator/health/readiness"
        ).forEach { path ->
            mockMvc.get(path)
                .andExpect {
                    status { isOk() }
                    header { exists(CorrelationIdContext.HEADER_NAME) }
                    jsonPath("$.status") { value("UP") }
                    jsonPath("$.components") { doesNotExist() }
                    jsonPath("$.details") { doesNotExist() }
                    jsonPath("$.db") { doesNotExist() }
                    jsonPath("$.redis") { doesNotExist() }
                }
        }
    }

    @Test
    @Tag("migration")
    fun `applies Flyway migrations V1 through V19 and initializes existing products`() {
        val appliedVersions = flyway.info().applied()
            .mapNotNull { it.version?.version }

        assertThat(appliedVersions).containsExactly(
            "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "14", "15", "16", "17", "18", "19"
        )
        val existingStock = jdbcTemplate.queryForList(
            "SELECT stock_quantity FROM products WHERE id IN (1, 2, 3) ORDER BY id",
            Int::class.java
        )
        assertThat(existingStock).containsExactly(0, 0, 0)
        val existingActive = jdbcTemplate.queryForList(
            "SELECT active FROM products WHERE id IN (1, 2, 3) ORDER BY id",
            Boolean::class.java
        )
        assertThat(existingActive).containsExactly(true, true, true)
    }

    @Test
    fun `without PAY JP the webhook path has no handler, so nothing is accepted or stored`() {
        mockMvc.post("/api/webhooks/payjp") {
            header("X-Payjp-Webhook-Token", "whtok_" + "infrastructuredummy")
            contentType = org.springframework.http.MediaType.APPLICATION_JSON
            content = """{"id":"evnt_mock","type":"payment_flow.succeeded","livemode":false,"data":{"id":"pfw_mock"}}"""
        }.andExpect { status { isNotFound() } }

        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM payjp_webhook_events", Int::class.java)).isZero()
    }

    @Test
    @Tag("migration")
    fun `migrates legacy unpaid orders on a database that already holds them`() {
        // The whole-history migration test runs against empty tables, so the UPDATE in
        // V11 matches nothing and the CHECK it has to satisfy is never exercised. This
        // test stops at V10, seeds the rows a real demo database holds, and only then
        // applies V11 -- which is the only way the ordering bug becomes visible.
        val legacyDatabase = DemoMariaDb()
        legacyDatabase.start()
        try {
            val dataSource = DriverManagerDataSource(
                legacyDatabase.jdbcUrl,
                legacyDatabase.username,
                legacyDatabase.password
            )
            Flyway.configure()
                .dataSource(dataSource)
                .target(MigrationVersion.fromVersion("10"))
                .load()
                .migrate()
            val legacyJdbc = JdbcTemplate(dataSource)

            // A pre-checkout order: PENDING with no payment attempt behind it.
            legacyJdbc.update(
                "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'PENDING', ?)",
                7_001L, 10_000L
            )
            // Identified by its owner rather than LAST_INSERT_ID(): DriverManagerDataSource
            // opens a fresh connection per call, and that function is per-connection.
            val legacyOrderId = requireNotNull(
                legacyJdbc.queryForObject(
                    "SELECT id FROM orders WHERE user_id = ?", Long::class.java, 7_001L
                )
            )
            // Orders in every other state, which must come through untouched.
            listOf("PREPARING", "SHIPPED", "DELIVERED", "CANCELLED").forEach { status ->
                legacyJdbc.update(
                    "INSERT INTO orders (user_id, status, total_amount) VALUES (?, ?, ?)",
                    7_002L, status, 2_000L
                )
            }

            // This test isolates the V10 -> V11 upgrade; later migrations are covered separately.
            val result = Flyway.configure()
                .dataSource(dataSource)
                .target(MigrationVersion.fromVersion("11"))
                .load()
                .migrate()

            // Before the fix this threw: V11 wrote LEGACY_UNPAID while the V10 CHECK
            // still forbade it, and Flyway reported a failed migration.
            assertThat(result.migrationsExecuted).isEqualTo(1)
            assertThat(result.success).isTrue()

            assertThat(
                legacyJdbc.queryForObject(
                    "SELECT status FROM orders WHERE id = ?", String::class.java, legacyOrderId
                )
            ).isEqualTo("LEGACY_UNPAID")

            // Everything that was not an unpaid PENDING order is left exactly as it was.
            assertThat(
                legacyJdbc.queryForList(
                    "SELECT status FROM orders WHERE id <> ? ORDER BY id",
                    String::class.java,
                    legacyOrderId
                )
            ).containsExactly("PREPARING", "SHIPPED", "DELIVERED", "CANCELLED")

            // The replacement constraint is in force: the new value is accepted and an
            // unknown one is still refused.
            legacyJdbc.update(
                "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'LEGACY_UNPAID', ?)",
                7_003L, 1_000L
            )
            org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
                legacyJdbc.update(
                    "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'REFUNDED', ?)",
                    7_003L, 1_000L
                )
            }
        } finally {
            legacyDatabase.stop()
        }
    }

    @Test
    @Tag("migration")
    fun `V15 keeps every stored password hash and only lets a new row omit one`() {
        val v14Database = DemoMariaDb()
        v14Database.start()
        try {
            val dataSource = DriverManagerDataSource(v14Database.jdbcUrl, v14Database.username, v14Database.password)
            Flyway.configure().dataSource(dataSource).target(MigrationVersion.fromVersion("14")).load().migrate()
            val jdbc = JdbcTemplate(dataSource)
            val hash = "\$2a\$10\$abcdefghijklmnopqrstuuMRpZ7OQ6XkD4vXnU8ZxZbQ7mGqFQe2a"
            jdbc.update("INSERT INTO users (email, password_hash, name, role) VALUES ('v14@example.test', ?, 'V14', 'ADMIN')", hash)
            org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
                jdbc.update("INSERT INTO users (email, password_hash, name, role) VALUES ('none@example.test', NULL, 'None', 'USER')")
            }

            val result = Flyway.configure().dataSource(dataSource).target(MigrationVersion.fromVersion("15")).load().migrate()

            assertThat(result.migrationsExecuted).isEqualTo(1)
            assertThat(
                jdbc.queryForMap("SELECT password_hash, name, role FROM users WHERE email = 'v14@example.test'")
            ).isEqualTo(mapOf("password_hash" to hash, "name" to "V14", "role" to "ADMIN"))
            jdbc.update("INSERT INTO users (email, password_hash, name, role) VALUES ('none@example.test', NULL, 'None', 'USER')")
            assertThat(
                jdbc.queryForObject(
                    """
                    SELECT CONCAT(IS_NULLABLE, ':', COLUMN_TYPE) FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users' AND COLUMN_NAME = 'password_hash'
                    """.trimIndent(),
                    String::class.java
                )
            ).isEqualTo("YES:varchar(255)")
        } finally {
            v14Database.stop()
        }
    }

    @Test
    @Tag("migration")
    fun `every table stores text in utf8mb4 whatever the database defaults to`() {
        // The database of this test defaults to latin1, so a table or a column that names no
        // character set shows here (#247). ascii is always named, for identifiers.
        assertThat(jdbcTemplate.queryForObject("SELECT @@character_set_database", String::class.java)).isEqualTo("latin1")
        val others = jdbcTemplate.queryForList(
            """
            SELECT CONCAT(table_name, '.', column_name, ':', character_set_name) FROM information_schema.columns
            WHERE table_schema = DATABASE() AND table_name <> 'flyway_schema_history' AND character_set_name NOT IN ('utf8mb4', 'ascii')
            UNION ALL
            SELECT CONCAT(table_name, ':', table_collation) FROM information_schema.tables
            WHERE table_schema = DATABASE() AND table_name <> 'flyway_schema_history' AND table_collation NOT LIKE 'utf8mb4%'
            """.trimIndent(),
            String::class.java
        )
        assertThat(others).isEmpty()
    }

    @Test
    fun `a member with a Japanese name signs up and reads the same name back`() {
        val email = "japanese-name-${UUID.randomUUID()}@example.test"
        try {
            mockMvc.post("/api/public/auth/signup") {
                contentType = org.springframework.http.MediaType.APPLICATION_JSON
                content = """{"email":"$email","password":"password-123","name":"見本 会員 😀"}"""
            }.andExpect {
                status { isCreated() }
                jsonPath("$.user.name") { value("見本 会員 😀") }
            }
            assertThat(jdbcTemplate.queryForObject("SELECT name FROM users WHERE email = ?", String::class.java, email))
                .isEqualTo("見本 会員 😀")
        } finally {
            jdbcTemplate.update("DELETE FROM users WHERE email = ?", email)
        }
    }

    @Test
    @Tag("migration")
    fun `V19 keeps every member and category, keeps emails unique and stores Japanese`() {
        val v18Database = DemoMariaDb()
        v18Database.start()
        try {
            val dataSource = DriverManagerDataSource(v18Database.jdbcUrl, v18Database.username, v18Database.password)
            Flyway.configure().dataSource(dataSource).target(MigrationVersion.fromVersion("18")).load().migrate()
            val jdbc = JdbcTemplate(dataSource)
            val addMember = "INSERT INTO users (email, password_hash, name, role) VALUES (?, ?, ?, ?)"
            jdbc.update(addMember, "first@example.test", "\$2a\$10\$hash", "First", "ADMIN")
            // latin1 holds this name, in other bytes than utf8mb4.
            jdbc.update(addMember, "second@example.test", null, "José Müller", "USER")
            jdbc.update("INSERT INTO categories (name, description) VALUES ('Café', 'Crème'), ('Tea', NULL)")
            // What the Demo answered with a 500.
            org.junit.jupiter.api.assertThrows<org.springframework.jdbc.BadSqlGrammarException> {
                jdbc.update(addMember, "third@example.test", null, "見本 会員", "USER")
            }
            org.junit.jupiter.api.assertThrows<org.springframework.jdbc.BadSqlGrammarException> {
                jdbc.update("INSERT INTO categories (name) VALUES ('食器')")
            }
            val rows = { listOf("users", "categories").map { jdbc.queryForList("SELECT * FROM $it ORDER BY id") } }
            // Everything about the columns and the keys but the character set and its collation.
            val shape = {
                listOf(
                    """
                    SELECT table_name, column_name, column_type, is_nullable, column_default, extra, ordinal_position
                    FROM information_schema.columns
                    """,
                    "SELECT table_name, index_name, seq_in_index, column_name, non_unique, sub_part FROM information_schema.statistics"
                ).map { jdbc.queryForList("$it WHERE table_schema = DATABASE() AND table_name IN ('users', 'categories') ORDER BY 1, 2, 3") }
            }
            val (rowsBefore, shapeBefore) = rows() to shape()

            val result = Flyway.configure().dataSource(dataSource).target(MigrationVersion.fromVersion("19")).load().migrate()

            assertThat(result.migrationsExecuted).isEqualTo(1)
            assertThat(rows()).isEqualTo(rowsBefore)
            assertThat(shape()).isEqualTo(shapeBefore)
            listOf("first@example.test", "FIRST@example.test").forEach { taken ->
                org.junit.jupiter.api.assertThrows<DuplicateKeyException> { jdbc.update(addMember, taken, null, "Again", "USER") }
            }
            jdbc.update(addMember, "third@example.test", null, "見本 会員", "USER")
            jdbc.update("INSERT INTO categories (name) VALUES ('食器')")
            assertThat(jdbc.queryForObject("SELECT name FROM users WHERE email = 'third@example.test'", String::class.java)).isEqualTo("見本 会員")
            assertThat(jdbc.queryForObject("SELECT name FROM categories WHERE name = '食器'", String::class.java)).isEqualTo("食器")
        } finally {
            v18Database.stop()
        }
    }

    @Test
    @Tag("migration")
    fun `upgrades a populated V11 database through V12 and V13`() {
        // The whole-history test migrates empty tables, so V12's constraint swap and
        // V13's uniqueness index never meet rows that could violate them. This stops
        // at V11, seeds a database shaped like the deployed one, and only then applies
        // V12 and V13.
        val v11Database = DemoMariaDb()
        v11Database.start()
        try {
            val dataSource = DriverManagerDataSource(
                v11Database.jdbcUrl,
                v11Database.username,
                v11Database.password
            )
            Flyway.configure()
                .dataSource(dataSource)
                .target(MigrationVersion.fromVersion("11"))
                .load()
                .migrate()
            val v11Jdbc = JdbcTemplate(dataSource)

            // Valid V11 data: every status the V11 constraint allows, plus a paid order
            // carrying a settled charge, which is what V13's uniqueness applies to.
            listOf("LEGACY_UNPAID", "PAYMENT_PENDING", "PREPARING", "SHIPPED", "DELIVERED", "CANCELLED")
                .forEach { status ->
                    v11Jdbc.update(
                        "INSERT INTO orders (user_id, status, total_amount) VALUES (?, ?, ?)",
                        9_001L, status, 3_000L
                    )
                }
            v11Jdbc.update(
                "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'PENDING', ?)",
                9_002L, 5_000L
            )
            val paidOrderId = requireNotNull(
                v11Jdbc.queryForObject(
                    "SELECT id FROM orders WHERE user_id = ?", Long::class.java, 9_002L
                )
            )
            v11Jdbc.update(
                """
                INSERT INTO payment_attempts
                    (idempotency_key, request_fingerprint, order_id, amount_jpy, status, external_payment_id)
                VALUES (?, ?, ?, ?, 'SUCCESS', 'mock-payment:v11-seed')
                """.trimIndent(),
                "v11-seed-key", "a".repeat(64), paidOrderId, 5_000L
            )
            val chargeId = requireNotNull(
                v11Jdbc.queryForObject(
                    "SELECT id FROM payment_attempts WHERE idempotency_key = ?",
                    Long::class.java,
                    "v11-seed-key"
                )
            )

            val result = Flyway.configure()
                .dataSource(dataSource)
                .target(MigrationVersion.fromVersion("13"))
                .load()
                .migrate()

            assertThat(result.migrationsExecuted).isEqualTo(2)
            assertThat(result.success).isTrue()

            // Existing rows came through untouched.
            assertThat(
                v11Jdbc.queryForObject(
                    "SELECT status FROM orders WHERE id = ?", String::class.java, paidOrderId
                )
            ).isEqualTo("PENDING")
            assertThat(
                v11Jdbc.queryForObject(
                    "SELECT COUNT(*) FROM orders WHERE user_id = ?", Int::class.java, 9_001L
                )
            ).isEqualTo(6)

            // Exactly one orders status constraint survives the V12 swap. A DROP with a
            // separate ADD could leave none at all if the ADD failed, because MariaDB
            // does not roll DDL back.
            assertThat(
                v11Jdbc.queryForObject(
                    """
                    SELECT COUNT(*) FROM information_schema.CHECK_CONSTRAINTS
                    WHERE CONSTRAINT_SCHEMA = DATABASE() AND CONSTRAINT_NAME = 'chk_orders_status'
                    """.trimIndent(),
                    Int::class.java
                )
            ).isEqualTo(1)

            // V12 widened it to admit the refund state, and still refuses anything else.
            v11Jdbc.update(
                "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'REFUND_PENDING', ?)",
                9_003L, 1_000L
            )
            org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
                v11Jdbc.update(
                    "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'REFUNDED', ?)",
                    9_003L, 1_000L
                )
            }

            // V12's own invariant: a completed refund must carry a provider reference.
            org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
                v11Jdbc.update(
                    """
                    INSERT INTO refund_attempts
                        (idempotency_key, request_fingerprint, order_id, payment_attempt_id,
                         amount_jpy, status, order_status_before)
                    VALUES (?, ?, ?, ?, ?, 'REFUNDED', 'PENDING')
                    """.trimIndent(),
                    "v12-no-reference", "b".repeat(64), paidOrderId, chargeId, 5_000L
                )
            }

            // V13: a second successful charge against the same order is refused, which
            // is what makes "the order's settled charge" a single thing a refund can
            // name. The first one was seeded before V13 ran, so this proves the index
            // took against real data rather than an empty table.
            org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
                v11Jdbc.update(
                    """
                    INSERT INTO payment_attempts
                        (idempotency_key, request_fingerprint, order_id, amount_jpy, status, external_payment_id)
                    VALUES (?, ?, ?, ?, 'SUCCESS', 'mock-payment:second')
                    """.trimIndent(),
                    "v13-second-success", "c".repeat(64), paidOrderId, 5_000L
                )
            }

            // Non-SUCCESS attempts for the same order stay legal: a retry produces them.
            v11Jdbc.update(
                """
                INSERT INTO payment_attempts
                    (idempotency_key, request_fingerprint, order_id, amount_jpy, status)
                VALUES (?, ?, ?, ?, 'FAILED')
                """.trimIndent(),
                "v13-failed-retry", "d".repeat(64), paidOrderId, 5_000L
            )

            // V13's other invariant: a refund may only start from a refundable status.
            org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
                v11Jdbc.update(
                    """
                    INSERT INTO refund_attempts
                        (idempotency_key, request_fingerprint, order_id, payment_attempt_id,
                         amount_jpy, status, order_status_before)
                    VALUES (?, ?, ?, ?, ?, 'PENDING', 'SHIPPED')
                    """.trimIndent(),
                    "v13-bad-before", "e".repeat(64), paidOrderId, chargeId, 5_000L
                )
            }
        } finally {
            v11Database.stop()
        }
    }

    @Test
    @Tag("migration")
    fun `migrates existing confirmed orders to preparing before adding status constraint`() {
        val legacyDatabase = DemoMariaDb()
        legacyDatabase.start()
        try {
            val dataSource = DriverManagerDataSource(
                legacyDatabase.jdbcUrl,
                legacyDatabase.username,
                legacyDatabase.password
            )
            Flyway.configure()
                .dataSource(dataSource)
                .target(MigrationVersion.fromVersion("5"))
                .load()
                .migrate()
            val legacyJdbcTemplate = JdbcTemplate(dataSource)
            legacyJdbcTemplate.update(
                "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'CONFIRMED', ?)",
                uniqueUserId(),
                10_000L
            )

            val migrationResult = Flyway.configure()
                .dataSource(dataSource)
                .load()
                .migrate()

            // V6 through V19.
            assertThat(migrationResult.migrationsExecuted).isEqualTo(14)
            assertThat(legacyJdbcTemplate.queryForObject(
                "SELECT status FROM orders LIMIT 1",
                String::class.java
            )).isEqualTo("PREPARING")
            assertThat(legacyJdbcTemplate.queryForObject(
                "SELECT shipping_recipient_name FROM orders LIMIT 1",
                String::class.java
            )).isNull()
            org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
                legacyJdbcTemplate.update(
                    "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'CONFIRMED', ?)",
                    uniqueUserId(),
                    10_000L
                )
            }
        } finally {
            legacyDatabase.stop()
        }
    }

    @Test
    @Transactional
    fun `persists selects and updates payment attempts without storing payment method plaintext`() {
        val idempotencyKey = "payment-attempt-${UUID.randomUUID()}"
        val paymentMethodId = "private-payment-method-${UUID.randomUUID()}"
        val request = ChargePaymentRequest(
            amountJpy = 12_345L,
            paymentMethodId = paymentMethodId,
            idempotencyKey = idempotencyKey
        )
        val fingerprint = PaymentRequestFingerprint.from(request)

        val orderId = insertOrderRow()
        val created = paymentAttemptRepository.createPending(
            idempotencyKey, fingerprint, request.amountJpy, orderId
        )

        assertThat(created.id).isPositive()
        assertThat(created.idempotencyKey).isEqualTo(idempotencyKey)
        assertThat(created.requestFingerprint).isEqualTo(fingerprint)
        assertThat(created.amountJpy).isEqualTo(12_345L)
        assertThat(created.status).isEqualTo(PaymentAttemptStatus.PENDING)
        assertThat(created.externalPaymentId).isNull()
        assertThat(created.createdAt).isNotNull()
        assertThat(created.updatedAt).isNotNull()

        val storedRow = jdbcTemplate.queryForMap(
            "SELECT * FROM payment_attempts WHERE idempotency_key = ?",
            idempotencyKey
        )
        assertThat(storedRow.keys.none { it.contains("payment_method", ignoreCase = true) }).isTrue()
        assertThat(storedRow.values.filterNotNull().map(Any::toString))
            .noneMatch { it.contains(paymentMethodId) }

        val attemptId = requireNotNull(created.id)
        assertThat(paymentAttemptRepository.applyResult(
            attemptId,
            PaymentAttemptStatus.SUCCESS,
            "external-payment-${UUID.randomUUID()}"
        ).applied).isTrue()
        val succeeded = requireNotNull(paymentAttemptRepository.findByIdempotencyKey(idempotencyKey))
        assertThat(succeeded.status).isEqualTo(PaymentAttemptStatus.SUCCESS)
        assertThat(succeeded.externalPaymentId).startsWith("external-payment-")

        val timeoutKey = "payment-timeout-${UUID.randomUUID()}"
        val timeout = paymentAttemptRepository.createPending(
            timeoutKey, fingerprint, request.amountJpy, orderId
        )
        assertThat(paymentAttemptRepository.applyResult(
            requireNotNull(timeout.id),
            PaymentAttemptStatus.TIMEOUT,
            null
        ).applied).isTrue()
        assertThat(paymentAttemptRepository.findByIdempotencyKey(timeoutKey)?.status)
            .isEqualTo(PaymentAttemptStatus.TIMEOUT)
    }

    @Test
    @Transactional
    fun `database enforces payment attempt idempotency and persisted status constraints`() {
        val idempotencyKey = "payment-constraint-${UUID.randomUUID()}"
        val fingerprint = "a".repeat(64)
        val orderId = insertOrderRow()
        paymentAttemptRepository.createPending(idempotencyKey, fingerprint, 10_000L, orderId)

        org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
            paymentAttemptRepository.createPending(idempotencyKey, fingerprint, 10_000L, orderId)
        }
        org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
            jdbcTemplate.update(
                """
                INSERT INTO payment_attempts (
                    idempotency_key, request_fingerprint, amount_jpy, status
                ) VALUES (?, ?, ?, 'DUPLICATE')
                """.trimIndent(),
                "payment-duplicate-status-${UUID.randomUUID()}",
                fingerprint,
                10_000L
            )
        }
    }

    @Test
    fun `database allows only one concurrent payment attempt per idempotency key`() {
        val idempotencyKey = "payment-concurrent-${UUID.randomUUID()}"
        val fingerprint = "b".repeat(64)
        val concurrentOrderId = insertOrderRow()
        val ready = CountDownLatch(2)
        val start = CountDownLatch(1)
        val executor = Executors.newFixedThreadPool(2)

        try {
            val futures = List(2) {
                executor.submit<Boolean> {
                    ready.countDown()
                    start.await()
                    try {
                        paymentAttemptRepository.createPending(idempotencyKey, fingerprint, 20_000L, concurrentOrderId)
                        true
                    } catch (_: DataIntegrityViolationException) {
                        false
                    }
                }
            }
            assertThat(ready.await(10, TimeUnit.SECONDS)).isTrue()
            start.countDown()
            val results = futures.map { it.get(10, TimeUnit.SECONDS) }

            assertThat(results.count { it }).isEqualTo(1)
            assertThat(results.count { !it }).isEqualTo(1)
            assertThat(requireNotNull(jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM payment_attempts WHERE idempotency_key = ?",
                Long::class.java,
                idempotencyKey
            ))).isEqualTo(1L)
        } finally {
            executor.shutdownNow()
            jdbcTemplate.update("DELETE FROM payment_attempts WHERE idempotency_key = ?", idempotencyKey)
        }
    }

    @Test
    @Transactional
    fun `database rejects unsupported order status`() {
        org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
            jdbcTemplate.update(
                "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'UNKNOWN', ?)",
                uniqueUserId(),
                10_000L
            )
        }
    }

    @Test
    @Transactional
    fun `conditional order transition rejects a stale expected status`() {
        val saved = orderRepository.save(
            Order(
                id = null,
                userId = uniqueUserId(),
                status = OrderStatus.PENDING,
                items = emptyList(),
                totalAmount = 0L,
                createdAt = null
            )
        )
        val orderId = requireNotNull(saved.id)

        assertThat(orderRepository.transitionStatus(
            orderId,
            OrderStatus.PENDING,
            OrderStatus.PREPARING
        )).isTrue()
        assertThat(orderRepository.transitionStatus(
            orderId,
            OrderStatus.PENDING,
            OrderStatus.CANCELLED
        )).isFalse()
        assertThat(orderRepository.findById(orderId)?.status).isEqualTo(OrderStatus.PREPARING)
    }

    @Test
    @Transactional
    fun `reads lightweight order summaries while detail keeps full items`() {
        val userId = uniqueUserId()
        val productId = productRepository.create(
            product(stockQuantity = 20, namePrefix = "order-summary")
        )
        val initialTotal = orderQueryRepository.findSummaryPage(1, 1).total
        val statuses = listOf(OrderStatus.PENDING, OrderStatus.PREPARING, OrderStatus.SHIPPED)
        val savedOrders = statuses.mapIndexed { index, status ->
            orderRepository.save(
                Order(
                    id = null,
                    userId = userId,
                    status = status,
                    items = listOf(
                        orderItem(productId, "summary-item-${index + 1}-a", index + 1),
                        orderItem(productId, "summary-item-${index + 1}-b", index + 2)
                    ),
                    totalAmount = (index + 1) * 10_000L,
                    createdAt = null,
                    shippingAddress = shippingAddress()
                )
            )
        }
        val expectedDescending = savedOrders.map { requireNotNull(it.id) }.sortedDescending()

        val userSummaries = orderService.getOrders(userId)

        assertThat(userSummaries.map { it.id }).containsExactlyElementsOf(expectedDescending)
        assertThat(userSummaries.map { it.userId }).containsOnly(userId)
        assertThat(userSummaries.map { it.status })
            .containsExactly(OrderStatus.SHIPPED, OrderStatus.PREPARING, OrderStatus.PENDING)
        assertThat(userSummaries.map { it.totalAmount }).containsExactly(30_000L, 20_000L, 10_000L)
        assertThat(userSummaries.map { it.createdAt }).doesNotContainNull()

        val adminPage = orderService.listAllOrders(page = 1, size = 2)

        assertThat(adminPage.items.map { it.id }).containsExactlyElementsOf(expectedDescending.take(2))
        assertThat(adminPage.page).isEqualTo(1)
        assertThat(adminPage.size).isEqualTo(2)
        assertThat(adminPage.total).isEqualTo(initialTotal + 3)
        assertThat(adminPage.totalPages).isEqualTo(((initialTotal + 4) / 2).toInt())

        val userDetail = orderService.getOrder(userId, expectedDescending.first())
        val adminDetail = orderService.getOrderAdmin(expectedDescending[1])
        assertThat(userDetail.items).hasSize(2)
        assertThat(adminDetail.items).hasSize(2)
        assertThat(userDetail.shippingAddress).isEqualTo(shippingAddress())
        assertThat(adminDetail.shippingAddress).isEqualTo(shippingAddress())
        assertThat(userDetail.items.map { it.name })
            .containsExactly("summary-item-3-a", "summary-item-3-b")
        assertThat(adminDetail.items.map { it.name })
            .containsExactly("summary-item-2-a", "summary-item-2-b")
    }

    @Test
    @Transactional
    fun `loads a legacy order without shipping address safely`() {
        jdbcTemplate.update(
            "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'PENDING', ?)",
            uniqueUserId(),
            10_000L
        )
        val orderId = requireNotNull(jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long::class.java))

        val legacyOrder = requireNotNull(orderRepository.findById(orderId))

        assertThat(legacyOrder.shippingAddress).isNull()
    }

    @Test
    @Transactional
    fun `searches products by keyword price sort and pagination`() {
        val keyword = "integration-${UUID.randomUUID()}"
        val products = listOf(
            Product(name = "$keyword-low", price = 10_100L, stockQuantity = 3, imageUrl = null, description = keyword),
            Product(name = "$keyword-middle", price = 20_200L, stockQuantity = 5, imageUrl = null, description = keyword),
            Product(name = "$keyword-high", price = 30_300L, stockQuantity = 7, imageUrl = null, description = keyword)
        )
        products.forEach(productRepository::create)

        val result = productRepository.search(
            ProductSearchCondition(
                keyword = keyword,
                minPrice = 10_000L,
                maxPrice = 31_000L,
                sort = "priceDesc",
                page = 1,
                size = 2
            )
        )

        assertThat(result.page).isEqualTo(1)
        assertThat(result.size).isEqualTo(2)
        assertThat(result.total).isEqualTo(3L)
        assertThat(result.totalPages).isEqualTo(2)
        assertThat(result.items.map(Product::price)).containsExactly(30_300L, 20_200L)
        assertThat(result.items.map(Product::name)).containsExactly("$keyword-high", "$keyword-middle")
        assertThat(result.items.map(Product::stockQuantity)).containsExactly(7, 5)
    }

    @Test
    @Transactional
    fun `persists selects and updates product stock quantity`() {
        val productId = productRepository.create(
            Product(
                name = "stock-mapping-${UUID.randomUUID()}",
                price = 15_000L,
                stockQuantity = 12,
                imageUrl = null,
                description = "stock mapping test"
            )
        )

        // Read straight from the column, past the MyBatis mapping.
        fun storedStock(): Int? = jdbcTemplate.queryForObject(
            "SELECT stock_quantity FROM products WHERE id = ?", Int::class.java, productId
        )

        val created = requireNotNull(productRepository.findById(productId))
        assertThat(created.stockQuantity).isEqualTo(12)

        // The field update writes the fields it is given and never the stock: the changes
        // it takes have no stock to carry.
        val renamed = "${created.name}-renamed"
        assertThat(productRepository.updateFields(productId, ProductFieldChanges(name = renamed))).isTrue()
        val updated = requireNotNull(productRepository.findById(productId))
        assertThat(updated.name).isEqualTo(renamed)
        assertThat(updated.stockQuantity).isEqualTo(12)
        assertThat(storedStock()).isEqualTo(12)

        // The stock changes only through compare-and-set against the current value.
        assertThat(productRepository.compareAndSetStock(productId, 12, 4)).isTrue()
        assertThat(productRepository.findById(productId)?.stockQuantity).isEqualTo(4)
        assertThat(storedStock()).isEqualTo(4)

        // 12 is stale now, so the change is refused and the stock is left as it was.
        assertThat(productRepository.compareAndSetStock(productId, 12, 9)).isFalse()
        assertThat(productRepository.findById(productId)?.stockQuantity).isEqualTo(4)
        assertThat(storedStock()).isEqualTo(4)
    }

    @Test
    @Transactional
    fun `updates only the product fields it is given`() {
        val productId = productRepository.create(
            Product(
                name = "partial-${UUID.randomUUID()}",
                price = 15_000L,
                stockQuantity = 7,
                imageUrl = "https://example.test/before.png",
                description = "before"
            )
        )
        val created = requireNotNull(productRepository.findById(productId))

        assertThat(productRepository.updateFields(productId, ProductFieldChanges(name = "renamed"))).isTrue()
        assertThat(productRepository.findById(productId)).isEqualTo(created.copy(name = "renamed"))

        // Zero, false and an empty string are values, not "leave it".
        val falsy = ProductFieldChanges(price = 0L, imageUrl = "", description = "", active = false)
        assertThat(productRepository.updateFields(productId, falsy)).isTrue()
        val expected = created.copy(name = "renamed", price = 0L, imageUrl = "", description = "", active = false)
        assertThat(productRepository.findById(productId)).isEqualTo(expected)

        // Nothing to set writes nothing.
        assertThat(productRepository.updateFields(productId, ProductFieldChanges())).isFalse()
        assertThat(productRepository.findById(productId)).isEqualTo(expected)
    }

    @Test
    @Transactional
    fun `database rejects negative product stock quantity`() {
        org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
            jdbcTemplate.update(
                """
                INSERT INTO products (name, price, stock_quantity, image_url, description)
                VALUES (?, ?, ?, ?, ?)
                """.trimIndent(),
                "negative-stock-${UUID.randomUUID()}",
                1_000L,
                -1,
                null,
                "negative stock test"
            )
        }
    }

    @Test
    @Transactional
    fun `database rejects invalid product active value`() {
        val productId = productRepository.create(
            product(stockQuantity = 1, namePrefix = "invalid-active")
        )

        org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
            jdbcTemplate.update(
                "UPDATE products SET active = 2 WHERE id = ?",
                productId
            )
        }
    }

    @Test
    @Transactional
    fun `deactivation retains product for admin and excludes it from public search and count`() {
        val keyword = "inactive-${UUID.randomUUID()}"
        val productId = productRepository.create(
            Product(
                name = keyword,
                price = 10_000L,
                stockQuantity = 3,
                imageUrl = null,
                description = keyword
            )
        )

        assertThat(productRepository.deactivate(productId)).isTrue()

        val stored = requireNotNull(productRepository.findById(productId))
        assertThat(stored.active).isFalse()
        assertThat(productRepository.findAll()).contains(stored)
        assertThat(productRepository.findActiveById(productId)).isNull()

        val result = productRepository.search(
            ProductSearchCondition(
                keyword = keyword,
                minPrice = null,
                maxPrice = null,
                sort = "newest",
                page = 1,
                size = 12
            )
        )
        assertThat(result.total).isZero()
        assertThat(result.items).isEmpty()
    }

    @Test
    @Transactional
    fun `inactive product rejects stock decrease but accepts stock restoration`() {
        val productId = productRepository.create(
            product(stockQuantity = 3, namePrefix = "inactive-stock")
        )
        assertThat(productRepository.deactivate(productId)).isTrue()

        assertThat(productRepository.decreaseStockIfAvailable(productId, 1)).isFalse()
        assertThat(productRepository.increaseStock(productId, 2)).isTrue()

        val stored = requireNotNull(productRepository.findById(productId))
        assertThat(stored.stockQuantity).isEqualTo(5)
        assertThat(stored.active).isFalse()
    }

    @Test
    fun `inactive product remains visible in cart and blocks cart mutation and order`() {
        val userId = uniqueUserId()
        val productId = productRepository.create(
            product(stockQuantity = 3, namePrefix = "inactive-cart")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, productId, 2)
        productRepository.deactivate(productId)

        try {
            val cart = cartService.getCart(userId)
            val line = cart.items.single()
            assertThat(line.productId).isEqualTo(productId)
            assertThat(line.quantity).isEqualTo(2)
            assertThat(line.available).isFalse()

            val addFailure = org.junit.jupiter.api.assertThrows<ApplicationException> {
                cartService.addItem(userId, productId, 1)
            }
            assertThat(addFailure.errorCode).isEqualTo(ApiErrorCode.PRODUCT_NOT_AVAILABLE)

            val updateFailure = org.junit.jupiter.api.assertThrows<ApplicationException> {
                cartService.updateItem(userId, productId, 1)
            }
            assertThat(updateFailure.errorCode).isEqualTo(ApiErrorCode.PRODUCT_NOT_AVAILABLE)

            val orderFailure = org.junit.jupiter.api.assertThrows<ApplicationException> {
                checkout(userId).order
            }
            assertThat(orderFailure.errorCode).isEqualTo(ApiErrorCode.PRODUCT_NOT_AVAILABLE)

            assertThat(cartRepository.findAll(userId)).containsExactly(CartItem(productId, 2))
            assertThat(orderRepository.findByUserId(userId)).isEmpty()
            val stored = requireNotNull(productRepository.findById(productId))
            assertThat(stored.stockQuantity).isEqualTo(3)
            assertThat(stored.active).isFalse()
        } finally {
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(productId)
        }
    }

    @Test
    fun `batch loads active and inactive cart products while preserving Redis order`() {
        val userId = uniqueUserId()
        val activeName = "batch-active-${UUID.randomUUID()}"
        val inactiveName = "batch-inactive-${UUID.randomUUID()}"
        val activeProductId = productRepository.create(
            Product(
                name = activeName,
                price = 1_100L,
                stockQuantity = 7,
                imageUrl = null,
                description = "batch query active product"
            )
        )
        val inactiveProductId = productRepository.create(
            Product(
                name = inactiveName,
                price = 2_200L,
                stockQuantity = 9,
                imageUrl = null,
                description = "batch query inactive product"
            )
        )
        val ghostProductId = Long.MAX_VALUE
        productRepository.deactivate(inactiveProductId)
        cartRepository.clear(userId)
        cartRepository.increment(userId, ghostProductId, 4)
        cartRepository.increment(userId, inactiveProductId, 3)
        cartRepository.increment(userId, activeProductId, 2)

        try {
            val productsById = productRepository.findByIds(
                listOf(inactiveProductId, ghostProductId, activeProductId)
            ).associateBy { requireNotNull(it.id) }

            assertThat(productsById.keys).containsExactlyInAnyOrder(activeProductId, inactiveProductId)
            val activeProduct = requireNotNull(productsById[activeProductId])
            assertThat(activeProduct.name).isEqualTo(activeName)
            assertThat(activeProduct.price).isEqualTo(1_100L)
            assertThat(activeProduct.stockQuantity).isEqualTo(7)
            assertThat(activeProduct.active).isTrue()
            val inactiveProduct = requireNotNull(productsById[inactiveProductId])
            assertThat(inactiveProduct.name).isEqualTo(inactiveName)
            assertThat(inactiveProduct.price).isEqualTo(2_200L)
            assertThat(inactiveProduct.stockQuantity).isEqualTo(9)
            assertThat(inactiveProduct.active).isFalse()

            val cart = cartService.getCart(userId)

            assertThat(cart.items.map { it.productId })
                .containsExactly(activeProductId, inactiveProductId)
            assertThat(cart.items.map { it.quantity }).containsExactly(2, 3)
            assertThat(cart.items.map { it.stockQuantity }).containsExactly(7, 9)
            assertThat(cart.items.map { it.available }).containsExactly(true, false)
            assertThat(cart.totalQuantity).isEqualTo(5)
            assertThat(cart.totalAmount).isEqualTo(8_800L)
            assertThat(cartRepository.findAll(userId)).containsExactly(
                CartItem(activeProductId, 2),
                CartItem(inactiveProductId, 3),
                CartItem(ghostProductId, 4)
            )
        } finally {
            cartRepository.clear(userId)
            deleteProduct(inactiveProductId)
            deleteProduct(activeProductId)
        }
    }

    @Test
    @Transactional
    fun `conditionally decreases stock without allowing a negative value`() {
        val productId = productRepository.create(
            product(stockQuantity = 3, namePrefix = "conditional-stock")
        )

        assertThat(productRepository.decreaseStockIfAvailable(productId, 2)).isTrue()
        assertThat(productRepository.findById(productId)?.stockQuantity).isEqualTo(1)
        assertThat(productRepository.decreaseStockIfAvailable(productId, 2)).isFalse()
        assertThat(productRepository.findById(productId)?.stockQuantity).isEqualTo(1)
    }

    @Test
    fun `rolls back earlier stock decrease when another order item is insufficient`() {
        val userId = uniqueUserId()
        val availableProductId = productRepository.create(
            product(stockQuantity = 1, namePrefix = "rollback-available")
        )
        val unavailableProductId = productRepository.create(
            product(stockQuantity = 0, namePrefix = "rollback-unavailable")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, availableProductId, 1)
        cartRepository.increment(userId, unavailableProductId, 1)

        try {
            val exception = org.junit.jupiter.api.assertThrows<ApplicationException> {
                checkout(userId).order
            }

            assertThat(exception.errorCode).isEqualTo(ApiErrorCode.INSUFFICIENT_STOCK)
            assertThat(productRepository.findById(availableProductId)?.stockQuantity).isEqualTo(1)
            assertThat(productRepository.findById(unavailableProductId)?.stockQuantity).isZero()
            assertThat(orderRepository.findByUserId(userId)).isEmpty()
            assertThat(cartRepository.findAll(userId)).containsExactly(
                CartItem(availableProductId, 1),
                CartItem(unavailableProductId, 1)
            )
        } finally {
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(availableProductId)
            deleteProduct(unavailableProductId)
        }
    }

    @Test
    fun `allows only one of two concurrent orders for the last item`() {
        val productName = "concurrent-stock-${UUID.randomUUID()}"
        val productId = productRepository.create(
            Product(
                name = productName,
                price = 25_000L,
                stockQuantity = 1,
                imageUrl = null,
                description = "concurrent order test"
            )
        )
        val userIds = listOf(uniqueUserId(), uniqueUserId())
        userIds.forEach { userId ->
            cartRepository.clear(userId)
            cartRepository.increment(userId, productId, 1)
        }
        val start = CountDownLatch(1)
        val executor = Executors.newFixedThreadPool(userIds.size)

        try {
            val futures = userIds.map { userId ->
                executor.submit<Pair<Long, ApiErrorCode?>> {
                    start.await()
                    try {
                        checkout(userId).order
                        userId to null
                    } catch (exception: ApplicationException) {
                        userId to exception.errorCode
                    }
                }
            }
            start.countDown()
            val attempts = futures.map { it.get(10, TimeUnit.SECONDS) }
            val successUserId = attempts.single { it.second == null }.first
            val failedAttempt = attempts.single { it.second != null }

            assertThat(failedAttempt.second).isEqualTo(ApiErrorCode.INSUFFICIENT_STOCK)
            assertThat(productRepository.findById(productId)?.stockQuantity).isZero()

            val savedOrder = orderRepository.findByUserId(successUserId).single()
            val savedItem = savedOrder.items.single()
            assertThat(savedItem.productId).isEqualTo(productId)
            assertThat(savedItem.name).isEqualTo(productName)
            assertThat(savedItem.price).isEqualTo(25_000L)
            assertThat(savedItem.quantity).isEqualTo(1)
            assertThat(savedItem.lineAmount).isEqualTo(25_000L)

            assertThat(cartRepository.findAll(successUserId)).isEmpty()
            assertThat(cartRepository.findAll(failedAttempt.first))
                .containsExactly(CartItem(productId, 1))
        } finally {
            executor.shutdownNow()
            userIds.forEach { userId ->
                cartRepository.clear(userId)
                deleteOrdersForUser(userId)
            }
            deleteProduct(productId)
        }
    }

    @Test
    fun `declined payment restores exact stock and leaves the cart untouched`() {
        val userId = uniqueUserId()
        val productId = productRepository.create(
            product(stockQuantity = 5, namePrefix = "declined-restore")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, productId, 3)

        try {
            val result = checkout(userId, paymentMethodId = "mock:declined")

            assertThat(result.outcome).isEqualTo(CheckoutOutcome.DECLINED)
            assertThat(result.order.status).isEqualTo(OrderStatus.CANCELLED)
            // The reservation is fully undone: no payment was established, so
            // compensating needs no refund.
            assertThat(productRepository.findById(productId)?.stockQuantity).isEqualTo(5)
            // The customer keeps their basket so they can retry with another card.
            assertThat(cartRepository.findAll(userId)).containsExactly(CartItem(productId, 3))
        } finally {
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(productId)
        }
    }

    @Test
    fun `successful payment confirms the order and removes only the reserved cart lines`() {
        val userId = uniqueUserId()
        val reservedId = productRepository.create(
            product(stockQuantity = 5, namePrefix = "paid-reserved")
        )
        val addedLaterId = productRepository.create(
            product(stockQuantity = 5, namePrefix = "paid-added-later")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, reservedId, 3)

        try {
            val result = checkout(userId)

            assertThat(result.outcome).isEqualTo(CheckoutOutcome.PAID)
            assertThat(result.order.status).isEqualTo(OrderStatus.PENDING)
            assertThat(productRepository.findById(reservedId)?.stockQuantity).isEqualTo(2)
            assertThat(cartRepository.findAll(userId)).isEmpty()

            // A paid order cannot be cancelled: doing so would owe the customer money.
            val refused = org.junit.jupiter.api.assertThrows<ApplicationException> {
                orderService.cancelOrder(userId, requireNotNull(result.order.id))
            }
            assertThat(refused.errorCode).isEqualTo(ApiErrorCode.ORDER_CANCELLATION_REQUIRES_REFUND)
            assertThat(productRepository.findById(reservedId)?.stockQuantity).isEqualTo(2)
        } finally {
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(reservedId)
            deleteProduct(addedLaterId)
        }
    }

    @Test
    fun `declined payment restores stock of a product deactivated meanwhile`() {
        val userId = uniqueUserId()
        val productId = productRepository.create(
            product(stockQuantity = 5, namePrefix = "inactive-declined-restore")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, productId, 3)

        try {
            // Reserve while the product is still sold, then withdraw it, then let the
            // charge fail. Compensation must return the stock regardless: it came from
            // this product and has to go back to it whether or not it is still listed.
            val reserveOutcome = checkoutReservationService.reserve(
                CheckoutCommand(
                    userId = userId,
                    shippingAddress = shippingAddress(),
                    paymentMethodId = "mock:declined",
                    idempotencyKey = "inactive-declined-${UUID.randomUUID()}"
                )
            )
            val reserved = (reserveOutcome as ReserveOutcome.Reserved).reservation
            assertThat(productRepository.findById(productId)?.stockQuantity).isEqualTo(2)
            assertThat(productRepository.deactivate(productId)).isTrue()

            paymentResultService.record(
                reserved.paymentAttemptId,
                ChargePaymentResult(ChargePaymentStatus.DECLINED)
            )
            val finalized = checkoutFinalizeService.finalize(
                requireNotNull(reserved.order.id),
                PaymentAttemptStatus.DECLINED
            )

            assertThat(finalized.changed).isTrue()
            assertThat(finalized.order.status).isEqualTo(OrderStatus.CANCELLED)
            val stored = requireNotNull(productRepository.findById(productId))
            assertThat(stored.stockQuantity).isEqualTo(5)
            assertThat(stored.active).isFalse()
        } finally {
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(productId)
        }
    }

    @Test
    fun `keeps product order and cart consistent when deactivation races with order`() {
        val userId = uniqueUserId()
        val productId = productRepository.create(
            product(stockQuantity = 1, namePrefix = "deactivate-order-race")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, productId, 1)
        val start = CountDownLatch(1)
        val executor = Executors.newFixedThreadPool(2)

        try {
            val deactivateFuture = executor.submit<Boolean> {
                start.await()
                productRepository.deactivate(productId)
            }
            val orderFuture = executor.submit<ApiErrorCode?> {
                start.await()
                try {
                    checkout(userId).order
                    null
                } catch (exception: ApplicationException) {
                    exception.errorCode
                }
            }

            start.countDown()
            assertThat(deactivateFuture.get(10, TimeUnit.SECONDS)).isTrue()
            val orderError = orderFuture.get(10, TimeUnit.SECONDS)
            val stored = requireNotNull(productRepository.findById(productId))
            val orders = orderRepository.findByUserId(userId)

            assertThat(stored.active).isFalse()
            assertThat(stored.stockQuantity).isGreaterThanOrEqualTo(0)
            when (orderError) {
                null -> {
                    assertThat(stored.stockQuantity).isZero()
                    assertThat(orders).hasSize(1)
                    assertThat(orders.single().items).hasSize(1)
                    assertThat(cartRepository.findAll(userId)).isEmpty()
                }
                ApiErrorCode.PRODUCT_NOT_AVAILABLE -> {
                    assertThat(stored.stockQuantity).isEqualTo(1)
                    assertThat(orders).isEmpty()
                    assertThat(cartRepository.findAll(userId)).containsExactly(CartItem(productId, 1))
                }
                else -> throw AssertionError("Unexpected order result: $orderError")
            }
        } finally {
            executor.shutdownNow()
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(productId)
        }
    }

    @Test
    fun `concurrent declined checkouts for one key never double restore stock`() {
        val userId = uniqueUserId()
        val productId = productRepository.create(
            product(stockQuantity = 2, namePrefix = "concurrent-declined")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, productId, 2)
        val idempotencyKey = "concurrent-declined-${UUID.randomUUID()}"
        val command = CheckoutCommand(
            userId = userId,
            shippingAddress = shippingAddress(),
            paymentMethodId = "mock:declined",
            idempotencyKey = idempotencyKey
        )
        val start = CountDownLatch(1)
        val executor = Executors.newFixedThreadPool(2)

        try {
            val futures = List(2) {
                executor.submit<CheckoutOutcome?> {
                    start.await()
                    try {
                        checkoutCoordinator.checkout(command).outcome
                    } catch (_: ApplicationException) {
                        null
                    }
                }
            }
            start.countDown()
            val outcomes = futures.map { it.get(10, TimeUnit.SECONDS) }

            // With stock exactly equal to the cart, the loser of the idempotency-key
            // race may instead fail earlier on stock, because a reservation is taken
            // before the key is claimed. Either way at least one caller settles, and
            // the invariants below must hold regardless of which path each took.
            assertThat(outcomes.filterNotNull()).isNotEmpty.allMatch { it == CheckoutOutcome.DECLINED }
            assertThat(productRepository.findById(productId)?.stockQuantity).isEqualTo(2)
            val attempts = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM payment_attempts WHERE idempotency_key = ?",
                Int::class.java,
                idempotencyKey
            )
            assertThat(attempts).isEqualTo(1)
        } finally {
            executor.shutdownNow()
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(productId)
        }
    }

    @Test
    fun `refuses user cancellation while an admin transition proceeds`() {
        val userId = uniqueUserId()
        val productId = productRepository.create(
            product(stockQuantity = 1, namePrefix = "admin-user-race")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, productId, 1)
        val orderId = requireNotNull(checkout(userId).order.id)
        val start = CountDownLatch(1)
        val executor = Executors.newFixedThreadPool(2)

        try {
            val futures = listOf(
                executor.submit<ApiErrorCode?> {
                    start.await()
                    try {
                        orderService.updateStatus(orderId, OrderStatus.PREPARING)
                        null
                    } catch (exception: ApplicationException) {
                        exception.errorCode
                    }
                },
                executor.submit<ApiErrorCode?> {
                    start.await()
                    try {
                        orderService.cancelOrder(userId, orderId)
                        null
                    } catch (exception: ApplicationException) {
                        exception.errorCode
                    }
                }
            )
            start.countDown()
            val attempts = futures.map { it.get(10, TimeUnit.SECONDS) }
            val finalOrder = requireNotNull(orderRepository.findById(orderId))
            val finalStock = productRepository.findById(productId)?.stockQuantity

            // Cancelling a paid order is closed until refunds exist, so the race the
            // old contract had is gone: the admin transition is the only one that can
            // win, and the stock stays with the order.
            assertThat(attempts).containsExactly(null, ApiErrorCode.ORDER_CANCELLATION_REQUIRES_REFUND)
            assertThat(finalOrder.status).isEqualTo(OrderStatus.PREPARING)
            assertThat(finalStock).isZero()
        } finally {
            executor.shutdownNow()
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(productId)
        }
    }

    @Test
    fun `database rejects hard delete for product referenced by order item`() {
        val userId = uniqueUserId()
        val productId = productRepository.create(
            product(stockQuantity = 1, namePrefix = "delete-restricted")
        )
        cartRepository.clear(userId)
        cartRepository.increment(userId, productId, 1)
        checkout(userId).order

        try {
            org.junit.jupiter.api.assertThrows<DataIntegrityViolationException> {
                jdbcTemplate.update("DELETE FROM products WHERE id = ?", productId)
            }

            assertThat(productRepository.findById(productId)).isNotNull()
        } finally {
            cartRepository.clear(userId)
            deleteOrdersForUser(userId)
            deleteProduct(productId)
        }
    }

    @Test
    @Transactional
    fun `saves an order and reloads generated identifiers`() {
        val productId = productRepository.create(
            product(stockQuantity = 2, namePrefix = "order-identifiers")
        )
        val order = Order(
            id = null,
            userId = 9_001L,
            status = OrderStatus.PENDING,
            items = listOf(
                OrderItem(
                    id = null,
                    orderId = 0L,
                    productId = productId,
                    name = "Integration Test Product",
                    price = 12_500L,
                    quantity = 2,
                    lineAmount = 25_000L
                )
            ),
            totalAmount = 25_000L,
            createdAt = null,
            shippingAddress = shippingAddress()
        )

        val saved = orderRepository.save(order)
        val orderId = requireNotNull(saved.id)
        val reloaded = requireNotNull(orderRepository.findById(orderId))
        val reloadedItem = reloaded.items.single()

        assertThat(orderId).isPositive()
        assertThat(reloaded.userId).isEqualTo(order.userId)
        assertThat(reloaded.status).isEqualTo(OrderStatus.PENDING)
        assertThat(reloaded.totalAmount).isEqualTo(order.totalAmount)
        assertThat(reloaded.shippingAddress).isEqualTo(order.shippingAddress)
        assertThat(reloaded.createdAt).isNotNull()
        assertThat(reloadedItem.id).isNotNull()
        assertThat(reloadedItem.orderId).isEqualTo(orderId)
        assertThat(reloadedItem.productId).isEqualTo(productId)
        assertThat(reloadedItem.name).isEqualTo("Integration Test Product")
        assertThat(reloadedItem.price).isEqualTo(12_500L)
        assertThat(reloadedItem.quantity).isEqualTo(2)
        assertThat(reloadedItem.lineAmount).isEqualTo(25_000L)
    }

    @Test
    fun `supports Redis cart lifecycle`() {
        val userId = ThreadLocalRandom.current().nextLong(1_000_000_000L, Long.MAX_VALUE)
        val firstProductId = 7_001L
        val secondProductId = 7_002L

        cartRepository.clear(userId)
        try {
            assertThat(cartRepository.findAll(userId)).isEmpty()

            assertThat(cartRepository.increment(userId, firstProductId, 2)).isEqualTo(2)
            assertThat(cartRepository.increment(userId, firstProductId, 3)).isEqualTo(5)
            assertThat(cartRepository.increment(userId, secondProductId, 1)).isEqualTo(1)

            cartRepository.setQuantity(userId, firstProductId, 7)
            assertThat(cartRepository.findAll(userId))
                .containsExactly(CartItem(firstProductId, 7), CartItem(secondProductId, 1))

            cartRepository.remove(userId, firstProductId)
            assertThat(cartRepository.findAll(userId))
                .containsExactly(CartItem(secondProductId, 1))

            cartRepository.clear(userId)
            assertThat(cartRepository.findAll(userId)).isEmpty()
        } finally {
            cartRepository.clear(userId)
        }
    }

    private fun product(stockQuantity: Int, namePrefix: String): Product = Product(
        name = "$namePrefix-${UUID.randomUUID()}",
        price = 10_000L,
        stockQuantity = stockQuantity,
        imageUrl = null,
        description = "stock integration test"
    )

    private fun orderItem(productId: Long, name: String, quantity: Int) = OrderItem(
        id = null,
        orderId = 0L,
        productId = productId,
        name = name,
        price = 1_000L,
        quantity = quantity,
        lineAmount = 1_000L * quantity
    )

    private fun shippingAddress() = ShippingAddress(
        recipientName = "Integration Recipient",
        postalCode = "100-0001",
        prefecture = "Tokyo",
        city = "Chiyoda-ku",
        addressLine1 = "Chiyoda 1-1",
        addressLine2 = "Integration Building 101",
        phoneNumber = "03-1234-5678"
    )

    /**
     * A bare order row for tests that only care about payment_attempts constraints.
     * These tests run inside a transaction, so a real checkout is not an option: its
     * REQUIRES_NEW steps run on another connection and could not see the order.
     */
    private fun insertOrderRow(): Long {
        val userId = uniqueUserId()
        jdbcTemplate.update(
            "INSERT INTO orders (user_id, status, total_amount) VALUES (?, 'PAYMENT_PENDING', ?)",
            userId,
            10_000L
        )
        return requireNotNull(
            jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long::class.java)
        )
    }

    /**
     * A real users row. Checkout locks the user FOR UPDATE, so a synthetic id would
     * silently skip the serialisation the guard depends on.
     */
    private fun uniqueUserId(): Long {
        val email = "infra-${UUID.randomUUID()}@example.test"
        jdbcTemplate.update(
            "INSERT INTO users (email, password_hash, name, role) VALUES (?, 'x', 'Test', 'USER')",
            email
        )
        return requireNotNull(jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long::class.java))
    }

    private fun deleteOrdersForUser(userId: Long) {
        val orderIds = jdbcTemplate.queryForList(
            "SELECT id FROM orders WHERE user_id = ?",
            Long::class.java,
            userId
        )
        orderIds.forEach { orderId ->
            // payment_attempts references orders since V10, so it has to go first.
            jdbcTemplate.update("DELETE FROM payment_attempts WHERE order_id = ?", orderId)
            jdbcTemplate.update("DELETE FROM order_items WHERE order_id = ?", orderId)
            jdbcTemplate.update("DELETE FROM orders WHERE id = ?", orderId)
        }
    }

    private fun deleteUser(userId: Long) {
        jdbcTemplate.update("DELETE FROM users WHERE id = ?", userId)
    }

    private fun deleteProduct(productId: Long) {
        jdbcTemplate.update("DELETE FROM products WHERE id = ?", productId)
    }

    companion object {
        @Container
        @ServiceConnection
        @JvmField
        val mariaDb = DemoMariaDb()

        @Container
        @ServiceConnection(name = "redis")
        @JvmField
        val redis = GenericContainer<Nothing>("redis:7").apply {
            withExposedPorts(6379)
        }
    }
}
