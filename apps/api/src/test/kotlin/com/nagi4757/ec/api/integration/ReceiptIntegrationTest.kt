package com.nagi4757.ec.api.integration

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.ObjectMapper
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.checkout.application.CheckoutCommand
import com.nagi4757.ec.api.checkout.application.CheckoutCoordinator
import com.nagi4757.ec.api.common.security.JwtTokenProvider
import com.nagi4757.ec.api.order.domain.model.ShippingAddress
import com.nagi4757.ec.api.product.domain.model.Product
import com.nagi4757.ec.api.product.domain.repository.ProductRepository
import com.nagi4757.ec.api.receipt.application.ReceiptStorageException
import com.nagi4757.ec.api.receipt.infra.s3.S3ReceiptStorage
import com.nagi4757.ec.api.refund.application.RefundCommand
import com.nagi4757.ec.api.refund.application.RefundCoordinator
import org.apache.pdfbox.Loader
import org.apache.pdfbox.text.PDFTextStripper
import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.BeforeEach
import org.junit.jupiter.api.Tag
import org.junit.jupiter.api.Test
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc
import org.springframework.boot.test.context.SpringBootTest
import org.springframework.boot.testcontainers.service.connection.ServiceConnection
import org.springframework.http.MediaType
import org.springframework.jdbc.core.JdbcTemplate
import org.springframework.test.context.ActiveProfiles
import org.springframework.test.context.DynamicPropertyRegistry
import org.springframework.test.context.DynamicPropertySource
import org.springframework.test.web.servlet.MockMvc
import org.springframework.test.web.servlet.get
import org.springframework.test.web.servlet.post
import org.testcontainers.containers.GenericContainer
import org.testcontainers.containers.MariaDBContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider
import software.amazon.awssdk.auth.credentials.AwsSessionCredentials
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider
import software.amazon.awssdk.core.sync.RequestBody
import software.amazon.awssdk.http.ContentStreamProvider
import software.amazon.awssdk.http.SdkHttpMethod
import software.amazon.awssdk.http.SdkHttpRequest
import software.amazon.awssdk.http.auth.aws.signer.AwsV4HttpSigner
import software.amazon.awssdk.regions.Region
import software.amazon.awssdk.services.s3.S3Client
import software.amazon.awssdk.services.s3.S3Configuration
import software.amazon.awssdk.services.s3.presigner.S3Presigner
import java.net.URI
import java.net.URLEncoder
import java.net.http.HttpClient
import java.net.http.HttpRequest
import java.net.http.HttpResponse
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.StandardCopyOption
import java.time.Duration
import java.time.Instant
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Receipts through the API, with the PDFs in a real S3-compatible server that checks
 * signatures, expiry and `If-None-Match` (Versity Gateway, Apache-2.0). Its IAM service
 * hands out the API's credentials as on the On-Demand host: short-lived ones of a role
 * that has only the planned permissions ([ROLE_PERMISSIONS]). Its policy evaluation is
 * not Amazon's (it answers 404 for a missing key without `s3:ListBucket`, where Amazon S3
 * answers 403), so the role still needs a check against Amazon S3.
 */
@Tag("integration")
@Testcontainers
@SpringBootTest(properties = ["app.receipt.storage=s3", "app.receipt.s3.bucket=${ReceiptIntegrationTest.BUCKET}", "app.receipt.s3.region=ap-northeast-1", "app.aws.credentials=file"])
@AutoConfigureMockMvc
@ActiveProfiles("integration-test")
class ReceiptIntegrationTest @Autowired constructor(
    private val mockMvc: MockMvc,
    private val objectMapper: ObjectMapper,
    private val jdbcTemplate: JdbcTemplate,
    private val productRepository: ProductRepository,
    private val cartRepository: CartRepository,
    private val checkoutCoordinator: CheckoutCoordinator,
    private val refundCoordinator: RefundCoordinator,
    private val tokens: JwtTokenProvider
) {
    private val http = HttpClient.newHttpClient()

    private data class Paid(val userId: Long, val orderId: Long)

    @BeforeEach
    fun validCredentials() = writeCredentials()

    @Test
    fun `the owner downloads a PDF of the order as it was when ordered, with no sign-in at the link`() {
        val paid = paidOrder("注文時の名前")
        jdbcTemplate.update("UPDATE products SET name = '変更後の名前' WHERE name = '注文時の名前'")

        assertThat(orderOf(paid)["receiptAvailable"].booleanValue()).isTrue()
        val file = download(linkOf(paid))

        assertThat(file.statusCode()).isEqualTo(200)
        assertThat(file.headers().firstValue("Content-Type")).hasValue("application/pdf")
        assertThat(file.headers().firstValue("Content-Disposition"))
            .hasValue("attachment; filename=\"receipt-demo-${paid.orderId}.pdf\"")
        assertThat(textOf(file)).contains("領収書（見本）", "注文番号 #${paid.orderId}", "受取 花子 様", "注文時の名前", "3,000円").doesNotContain("変更後")
    }

    @Test
    fun `the answer with the link is not cached and the link works for five minutes`() {
        val paid = paidOrder()

        val response = mockMvc.post("/api/user/orders/${paid.orderId}/receipt") {
            header("Authorization", bearer(paid.userId))
            contentType = MediaType.APPLICATION_JSON
            content = """{"language":"ko"}"""
        }.andExpect {
            status { isOk() }
            header { string("Cache-Control", org.hamcrest.Matchers.containsString("no-store")) }
        }.andReturn().response

        val url = objectMapper.readTree(response.contentAsString)["url"].textValue()
        assertThat(url).contains("X-Amz-Expires=300")
        assertThat(textOf(download(url))).contains("영수증(견본)")
    }

    @Test
    fun `another member gets the same answer as for an order that does not exist, and nothing is stored`() {
        val paid = paidOrder()
        val intruder = newUser()

        val other = refusal(intruder, paid.orderId)
        val missing = refusal(intruder, 999_999_999)

        assertThat(other).isEqualTo(404 to "ORDER_NOT_FOUND").isEqualTo(missing)
        assertThat(objectsOf(paid.orderId)).isEmpty()
        mockMvc.post("/api/user/orders/${paid.orderId}/receipt") {
            contentType = MediaType.APPLICATION_JSON
            content = """{"language":"ja"}"""
        }.andExpect { status { isUnauthorized() } }
    }

    @Test
    fun `a link opens one object only, and none without its signature`() {
        val first = URI(linkOf(paidOrder()))
        val second = URI(linkOf(paidOrder()))

        assertThat(download("$first".substringBefore('?')).statusCode()).isEqualTo(403)
        assertThat(download("$first".replace(first.rawPath, second.rawPath)).statusCode()).isEqualTo(403)
        assertThat(download("$first".replace("X-Amz-Expires=300", "X-Amz-Expires=3000")).statusCode()).isEqualTo(403)
    }

    @Test
    fun `an expired link opens nothing`() {
        val paid = paidOrder()
        linkOf(paid)
        val storage = storage(lifetime = Duration.ofSeconds(1))
        val link = storage.link(objectsOf(paid.orderId).single(), "x.pdf").url

        // Waits for the server's own clock to pass the second, not for a fixed time.
        val statuses = generateSequence { download(link).statusCode().also { if (it == 200) Thread.sleep(200) } }.take(50)
        assertThat(statuses.first { it != 200 }).isEqualTo(403)
    }

    @Test
    fun `a refunded order gets a new receipt that says so`() {
        val paid = paidOrder()
        linkOf(paid)
        refundCoordinator.refund(RefundCommand(paid.orderId, paid.userId, "receipt-${UUID.randomUUID()}"))

        assertThat(orderOf(paid)["status"].textValue()).isEqualTo("CANCELLED")
        assertThat(orderOf(paid)["receiptAvailable"].booleanValue()).isTrue()
        assertThat(textOf(download(linkOf(paid)))).contains("返金済み", "返金額 3,000円", "差引 0円")
        assertThat(objectsOf(paid.orderId)).hasSize(2)
    }

    @Test
    fun `requests at the same time all get a working link to one PDF`() {
        val paid = paidOrder()
        val start = CountDownLatch(1)
        val executor = Executors.newFixedThreadPool(8)
        try {
            val links = (1..8).map { executor.submit<String> { start.await(); linkOf(paid) } }
            start.countDown()
            val files = links.map { download(it.get(60, TimeUnit.SECONDS)) }

            assertThat(files).allSatisfy { assertThat(it.statusCode()).isEqualTo(200) }
            assertThat(files.map { it.body().toList() }.distinct()).hasSize(1)
            assertThat(objectsOf(paid.orderId)).hasSize(1)
        } finally {
            executor.shutdownNow()
        }
    }

    @Test
    fun `the first PDF stored at a key stays`() {
        val storage = storage()
        val key = "receipts/test/${UUID.randomUUID()}.pdf"

        assertThat(storage.exists(key)).isFalse()
        storage.storeIfAbsent(key, "first".toByteArray())
        storage.storeIfAbsent(key, "second".toByteArray())

        assertThat(storage.exists(key)).isTrue()
        assertThat(String(download(storage.link(key, "x.pdf").url).body())).isEqualTo("first")
    }

    @Test
    fun `a storage that does not answer fails the receipt within seconds, and orders keep working`() {
        val paid = paidOrder()
        s3.dockerClient.pauseContainerCmd(s3.containerId).exec()
        try {
            val started = System.nanoTime()
            assertThat(refusal(paid.userId, paid.orderId)).isEqualTo(503 to "RECEIPT_TEMPORARILY_UNAVAILABLE")
            assertThat(Duration.ofNanos(System.nanoTime() - started)).isLessThan(Duration.ofSeconds(8))

            assertThat(orderOf(paid)["status"].textValue()).isEqualTo("PENDING")
            paidOrder()
        } finally {
            s3.dockerClient.unpauseContainerCmd(s3.containerId).exec()
        }
        assertThat(download(linkOf(paid)).statusCode()).isEqualTo(200)
    }

    @Test
    fun `without valid credentials only receipts fail, and a new file works without a restart`() {
        val paid = paidOrder()
        val unavailable = 503 to "RECEIPT_TEMPORARILY_UNAVAILABLE"

        Files.delete(credentialsFile)
        assertThat(refusal(paid.userId, paid.orderId)).isEqualTo(unavailable)
        assertThat(orderOf(paid)["receiptAvailable"].booleanValue()).isTrue()
        paidOrder()
        writeCredentials()
        assertThat(download(linkOf(paid)).statusCode()).isEqualTo(200)

        writeCredentials(sessionCredentials + ("SecretAccessKey" to "another-secret"))
        assertThat(refusal(paid.userId, paid.orderId)).isEqualTo(unavailable)
        writeCredentials(sessionCredentials + ("Expiration" to Instant.now().minusSeconds(1).toString()))
        assertThat(refusal(paid.userId, paid.orderId)).isEqualTo(unavailable)
        writeCredentials()
        assertThat(download(linkOf(paid)).statusCode()).isEqualTo(200)
    }

    @Test
    fun `the planned permissions allow no deletion and no write outside the receipts`() {
        val key = "receipts/test/${UUID.randomUUID()}.pdf"
        client(role(sessionCredentials)).use { s3 ->
            listOf<(S3Client) -> Unit>(
                { it.deleteObject { r -> r.bucket(BUCKET).key(key) } },
                { it.putObject({ r -> r.bucket(BUCKET).key("elsewhere.pdf") }, RequestBody.empty()) }
            ).forEach { call -> assertThatThrownBy { call(s3) }.hasMessageContaining("Status Code: 403") }
        }
    }

    @Test
    fun `refused credentials and a missing bucket are failures, never an absent PDF`() {
        assertThatThrownBy { storage(credentials("wrong")).exists("receipts/x.pdf") }
            .isInstanceOf(ReceiptStorageException::class.java).hasMessage("HeadObject failed: HTTP 403")
        assertThatThrownBy { storage(bucket = "no-such-bucket").storeIfAbsent("receipts/x.pdf", byteArrayOf(1)) }
            .isInstanceOf(ReceiptStorageException::class.java).hasMessage("PutObject failed: NoSuchBucket")
    }

    @Test
    fun `an unpaid order and an unknown language are refused`() {
        val paid = paidOrder()
        jdbcTemplate.update("UPDATE orders SET status = 'REFUND_PENDING' WHERE id = ?", paid.orderId)

        assertThat(orderOf(paid)["receiptAvailable"].booleanValue()).isFalse()
        assertThat(refusal(paid.userId, paid.orderId)).isEqualTo(409 to "RECEIPT_NOT_AVAILABLE")
        listOf("""{"language":"en"}""", """{"language":null}""", "{}").forEach { body ->
            assertThat(refusal(paid.userId, paid.orderId, body)).isEqualTo(400 to "VALIDATION_FAILED")
        }
    }

    private fun bearer(userId: Long) = "Bearer ${tokens.createAccessToken(userId, "receipt@example.test", "USER")}"

    private fun orderOf(paid: Paid): JsonNode = objectMapper.readTree(
        mockMvc.get("/api/user/orders/${paid.orderId}") { header("Authorization", bearer(paid.userId)) }
            .andExpect { status { isOk() } }.andReturn().response.getContentAsString(Charsets.UTF_8)
    )

    private fun request(userId: Long, orderId: Long, body: String = """{"language":"ja"}""") =
        mockMvc.post("/api/user/orders/$orderId/receipt") {
            header("Authorization", bearer(userId))
            contentType = MediaType.APPLICATION_JSON
            content = body
        }.andReturn().response

    private fun linkOf(paid: Paid): String {
        val response = request(paid.userId, paid.orderId)
        assertThat(response.status).isEqualTo(200)
        return objectMapper.readTree(response.contentAsString)["url"].textValue()
    }

    private fun refusal(userId: Long, orderId: Long, body: String = """{"language":"ja"}"""): Pair<Int, String> =
        request(userId, orderId, body).let { it.status to objectMapper.readTree(it.contentAsString)["code"].textValue() }

    private fun download(url: String): HttpResponse<ByteArray> =
        http.send(HttpRequest.newBuilder(URI(url)).timeout(Duration.ofSeconds(10)).build(), HttpResponse.BodyHandlers.ofByteArray())

    private fun textOf(file: HttpResponse<ByteArray>): String =
        Loader.loadPDF(file.body()).use { PDFTextStripper().apply { sortByPosition = true }.getText(it) }

    private fun objectsOf(orderId: Long): List<String> =
        client().use { s3 -> s3.listObjectsV2 { it.bucket(BUCKET).prefix("receipts/v1/$orderId/") }.contents().map { it.key() } }

    private fun paidOrder(productName: String = "receipt-${UUID.randomUUID()}"): Paid {
        val userId = newUser()
        val productId = productRepository.create(Product(null, productName, 1_500, 10, null, null, true))
        cartRepository.increment(userId, productId, 2)
        val address = ShippingAddress("山田 太郎", "100-0001", "東京都", "千代田区", "千代田1-1", null, "0312345678")
        val result = checkoutCoordinator.checkout(CheckoutCommand(userId, address, "mock:success", "receipt-${UUID.randomUUID()}"))
        return Paid(userId, requireNotNull(result.order.id))
    }

    private fun newUser(): Long {
        val email = "receipt-${UUID.randomUUID()}@example.test"
        jdbcTemplate.update("INSERT INTO users (email, password_hash, name, role) VALUES (?, 'x', '受取 花子', 'USER')", email)
        return requireNotNull(jdbcTemplate.queryForObject("SELECT id FROM users WHERE email = ?", Long::class.java, email))
    }

    companion object {
        const val BUCKET = "receipts-test"
        private const val ACCESS_KEY = "localtest"
        private const val SECRET_KEY = "localtest-secret"

        @Container
        @ServiceConnection
        @JvmField
        val mariaDb = MariaDBContainer<Nothing>("mariadb:10.11")

        @Container
        @ServiceConnection(name = "redis")
        @JvmField
        val redis = GenericContainer<Nothing>("redis:7").apply { withExposedPorts(6379) }

        @Container
        @JvmField
        val s3 = GenericContainer<Nothing>("versity/versitygw:v1.12.0").apply {
            withEnv("ROOT_ACCESS_KEY_ID", ACCESS_KEY)
            withEnv("ROOT_SECRET_ACCESS_KEY", SECRET_KEY)
            // The IAM and STS service on 7071, and the S3 service on 7070 that asks it who may do what.
            withCreateContainerCmdModifier { it.withEntrypoint("sh", "-c") }
            commandParts = arrayOf(
                "mkdir -p /tmp/iam /tmp/data; versitygw --port :7071 iam --dir /tmp/iam --private-ports /tmp/iam.sock & " +
                    "until [ -S /tmp/iam.sock ]; do sleep 0.1; done; " +
                    "exec versitygw --port :7070 --region ap-northeast-1 --iam-standalone-endpoint /tmp/iam.sock posix /tmp/data"
            )
            withExposedPorts(7070, 7071)
        }

        /** What docs/order-receipts.md asks for. */
        private const val ROLE_PERMISSIONS =
            """{"Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],"Resource":"arn:aws:s3:::$BUCKET/receipts/*"},""" +
                """{"Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::$BUCKET"}"""

        /** A role with [ROLE_PERMISSIONS] and its credentials for one hour, as `aws sts assume-role` prints them. */
        private fun assumeRole(): Map<String, String> {
            val root = AwsBasicCredentials.create(ACCESS_KEY, SECRET_KEY)
            val role = "api"
            val host = "host"
            val account = "arn:aws:iam::000000000000"
            iam("iam", root, "Action" to "CreateUser", "UserName" to host)
            val key = iam("iam", root, "Action" to "CreateAccessKey", "UserName" to host)
            iam(
                "iam", root, "Action" to "CreateRole", "RoleName" to role, "AssumeRolePolicyDocument" to
                    """{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"AWS":"$account:user/$host"},"Action":"sts:AssumeRole"}]}"""
            )
            iam(
                "iam", root, "Action" to "PutRolePolicy", "RoleName" to role, "PolicyName" to "receipts",
                "PolicyDocument" to """{"Version":"2012-10-17","Statement":[$ROLE_PERMISSIONS]}"""
            )
            val session = iam(
                "sts", AwsBasicCredentials.create(key.element("AccessKeyId"), key.element("SecretAccessKey")),
                "Action" to "AssumeRole", "RoleArn" to "$account:role/$role", "RoleSessionName" to "api", "DurationSeconds" to "3600"
            )
            return listOf("AccessKeyId", "SecretAccessKey", "SessionToken", "Expiration").associateWith { session.element(it) }
        }

        private fun String.element(name: String): String = substringAfter("<$name>").substringBefore("</$name>")

        /** One signed call to the IAM or STS query API; the SDK modules for them are not a dependency. */
        private fun iam(service: String, credentials: AwsBasicCredentials, vararg parameters: Pair<String, String>): String {
            val uri = URI("http://${s3.host}:${s3.getMappedPort(7071)}/")
            val version = "Version" to if (service == "sts") "2011-06-15" else "2010-05-08"
            val body = (parameters.toList() + version).joinToString("&") { (name, value) -> "$name=${URLEncoder.encode(value, Charsets.UTF_8)}" }
            val unsigned = SdkHttpRequest.builder().method(SdkHttpMethod.POST).uri(uri)
                .putHeader("Content-Type", "application/x-www-form-urlencoded").build()
            val signed = AwsV4HttpSigner.create().sign {
                it.identity(credentials).request(unsigned).payload(ContentStreamProvider.fromUtf8String(body))
                    .putProperty(AwsV4HttpSigner.SERVICE_SIGNING_NAME, service)
                    .putProperty(AwsV4HttpSigner.REGION_NAME, "us-east-1")
            }.request()
            val request = HttpRequest.newBuilder(uri).POST(HttpRequest.BodyPublishers.ofString(body))
            signed.headers().filterKeys { it !in setOf("Host", "Content-Length") }
                .forEach { (name, values) -> values.forEach { request.header(name, it) } }
            val response = HttpClient.newHttpClient().send(request.build(), HttpResponse.BodyHandlers.ofString())
            check(response.statusCode() == 200) { "${parameters.first().second}: HTTP ${response.statusCode()}" }
            return response.body()
        }

        private fun credentials(secret: String) = StaticCredentialsProvider.create(AwsBasicCredentials.create(ACCESS_KEY, secret))

        private fun endpoint(): URI = URI("http://${s3.host}:${s3.getMappedPort(7070)}")

        private fun role(session: Map<String, String>) = StaticCredentialsProvider.create(
            AwsSessionCredentials.create(session.getValue("AccessKeyId"), session.getValue("SecretAccessKey"), session.getValue("SessionToken"))
        )

        private fun client(credentials: AwsCredentialsProvider = credentials(SECRET_KEY)): S3Client = S3Client.builder()
            .region(Region.AP_NORTHEAST_1).endpointOverride(endpoint()).forcePathStyle(true).credentialsProvider(credentials).build()

        private fun storage(
            credentials: AwsCredentialsProvider = credentials(SECRET_KEY),
            bucket: String = BUCKET,
            lifetime: Duration = Duration.ofMinutes(5)
        ): S3ReceiptStorage {
            val presigner = S3Presigner.builder().region(Region.AP_NORTHEAST_1).endpointOverride(endpoint())
                .serviceConfiguration(S3Configuration.builder().pathStyleAccessEnabled(true).build())
                .credentialsProvider(credentials).build()
            return S3ReceiptStorage(client(credentials), presigner, bucket, lifetime)
        }

        @DynamicPropertySource
        @JvmStatic
        fun receiptStorage(registry: DynamicPropertyRegistry) {
            client().use { it.createBucket { bucket -> bucket.bucket(BUCKET) } }
            registry.add("app.receipt.s3.endpoint") { endpoint().toString() }
            // The API starts without this file; each test finds a valid one (validCredentials).
            check(!Files.exists(credentialsFile))
            registry.add("app.aws.credentials-file") { credentialsFile.toString() }
        }

        private val credentialsFile: Path = Files.createTempDirectory("receipt-credentials").resolve("credentials.json")

        private val sessionCredentials: Map<String, String> by lazy { assumeRole() }

        /** Replaced as the host does it: a new file, then a rename. */
        private fun writeCredentials(credentials: Map<String, String> = sessionCredentials) {
            val next = Files.writeString(credentialsFile.resolveSibling("next"), ObjectMapper().writeValueAsString(credentials))
            Files.move(next, credentialsFile, StandardCopyOption.ATOMIC_MOVE)
        }

        @AfterAll
        @JvmStatic
        fun removeCredentials() {
            Files.deleteIfExists(credentialsFile)
            Files.deleteIfExists(credentialsFile.parent)
        }
    }
}
