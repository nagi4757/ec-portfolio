package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.cart.CartProperties
import com.nagi4757.ec.api.common.aws.StuckNameLookup
import org.testcontainers.containers.GenericContainer
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider
import software.amazon.awssdk.http.ExecutableHttpRequest
import software.amazon.awssdk.http.HttpExecuteRequest
import software.amazon.awssdk.http.HttpExecuteResponse
import software.amazon.awssdk.http.SdkHttpClient
import software.amazon.awssdk.http.apache5.Apache5HttpClient
import software.amazon.awssdk.regions.Region
import software.amazon.awssdk.services.dynamodb.DynamoDbClient
import software.amazon.awssdk.services.dynamodb.model.BillingMode
import software.amazon.awssdk.services.dynamodb.model.KeyType
import software.amazon.awssdk.services.dynamodb.model.ScalarAttributeType
import software.amazon.awssdk.utils.AttributeMap
import java.io.IOException
import java.net.URI
import java.util.concurrent.CopyOnWriteArrayList

/**
 * Amazon's local DynamoDB with the cart's table. It applies conditions, transactions and
 * their tokens like the service, but checks neither signatures nor permissions, and never
 * deletes expired items.
 */
class LocalDynamoDb : GenericContainer<LocalDynamoDb>("amazon/dynamodb-local:3.3.2") {
    init {
        // One database for every access key, as the credentials change during the tests.
        withCommand("-jar", "DynamoDBLocal.jar", "-inMemory", "-sharedDb")
        withExposedPorts(8000)
    }

    val settings: CartProperties.DynamoDbSettings
        get() = CartProperties.DynamoDbSettings(TABLE, "ap-northeast-1", "http://$host:${getMappedPort(8000)}")

    /** The SDK's own client, with none of the API's settings. */
    fun client(): DynamoDbClient = DynamoDbClient.builder()
        .region(Region.of(settings.region)).endpointOverride(URI.create(settings.endpoint)).credentialsProvider(CREDENTIALS).build()

    fun createTable() {
        client().use { client ->
            client.createTable { table ->
                table.tableName(TABLE).billingMode(BillingMode.PAY_PER_REQUEST)
                    .attributeDefinitions(
                        { it.attributeName("userId").attributeType(ScalarAttributeType.N) },
                        { it.attributeName("productId").attributeType(ScalarAttributeType.N) }
                    )
                    .keySchema(
                        { it.attributeName("userId").keyType(KeyType.HASH) },
                        { it.attributeName("productId").keyType(KeyType.RANGE) }
                    )
            }
        }
    }

    companion object {
        const val TABLE = "cart-test"
        val CREDENTIALS: StaticCredentialsProvider =
            StaticCredentialsProvider.create(AwsBasicCredentials.create("localtest", "localtest-secret"))
    }
}

/**
 * The API's HTTP client with a line that breaks: requests reach the server and are carried
 * out, but the next [answersToLose] answers to a write do not come back.
 */
class UnreliableHttp : SdkHttpClient.Builder<UnreliableHttp> {
    /** The operations that reached the server, in order. */
    val sent = CopyOnWriteArrayList<String>()

    @Volatile
    var answersToLose = 0

    /** Runs when an answer was lost: what another tab does before the SDK sends the request again. */
    @Volatile
    var afterLostAnswer: () -> Unit = {}

    /** Runs before a transaction is sent: what another tab does between this one's read and its write. */
    @Volatile
    var beforeTransaction: () -> Unit = {}

    override fun buildWithDefaults(defaults: AttributeMap): SdkHttpClient {
        val real = Apache5HttpClient.builder().buildWithDefaults(defaults)
        return object : SdkHttpClient by real {
            override fun prepareRequest(request: HttpExecuteRequest): ExecutableHttpRequest {
                val operation = request.operation()
                if (operation == "TransactWriteItems") beforeTransaction()
                val prepared = real.prepareRequest(request)
                return object : ExecutableHttpRequest by prepared {
                    override fun call(): HttpExecuteResponse {
                        val answer = prepared.call()
                        sent += operation
                        if (operation == "Query" || answersToLose == 0) return answer
                        answersToLose--
                        answer.responseBody().ifPresent { it.readAllBytes() }
                        afterLostAnswer()
                        throw IOException("the answer was lost")
                    }
                }
            }
        }
    }
}

/**
 * The API's HTTP client, with every request for [operation] held in the name lookup until
 * [lookup] answers.
 *
 * Those requests have connections of their own. None is open before the first of them, so
 * it has to look the name up, however fast the requests before it were.
 */
class StuckHttp(private val operation: String, private val lookup: StuckNameLookup) : SdkHttpClient.Builder<StuckHttp> {
    override fun buildWithDefaults(defaults: AttributeMap): SdkHttpClient {
        val real = Apache5HttpClient.builder().buildWithDefaults(defaults)
        val stuck = lookup.http().buildWithDefaults(defaults)
        return object : SdkHttpClient by real {
            override fun prepareRequest(request: HttpExecuteRequest): ExecutableHttpRequest =
                (if (request.operation() == operation) stuck else real).prepareRequest(request)

            override fun close() {
                stuck.close()
                real.close()
            }
        }
    }
}

private fun HttpExecuteRequest.operation(): String =
    httpRequest().firstMatchingHeader("X-Amz-Target").orElseThrow().substringAfter('.')
