package com.nagi4757.ec.api.cart.infra.dynamodb

import com.nagi4757.ec.api.cart.CartProperties
import com.nagi4757.ec.api.common.aws.OnlyWhileWaitedFor
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider
import software.amazon.awssdk.http.SdkHttpClient
import software.amazon.awssdk.http.apache5.Apache5HttpClient
import software.amazon.awssdk.regions.Region
import software.amazon.awssdk.services.dynamodb.DynamoDbClient
import java.net.URI
import java.time.Duration

/** The longest a single call may take, its retries included. */
internal val CALL_LIMIT: Duration = Duration.ofSeconds(2)

private val CONNECT_LIMIT = Duration.ofMillis(500)
private val ATTEMPT_LIMIT = Duration.ofMillis(700)
private const val MAX_ATTEMPTS = 3

/**
 * A client that gives up within [CALL_LIMIT]. The SDK's own defaults retry more often
 * and have no limit on the whole call, and a checkout waits for this call while it holds
 * a database connection. [DynamoDbCartRepository] stops waiting after the same time also
 * when the client does not give up.
 *
 * @param http replaced in tests only.
 */
internal fun cartDynamoDbClient(
    settings: CartProperties.DynamoDbSettings,
    credentials: AwsCredentialsProvider,
    http: SdkHttpClient.Builder<*> = Apache5HttpClient.builder()
        .connectionTimeout(CONNECT_LIMIT)
        .connectionAcquisitionTimeout(CONNECT_LIMIT)
        .socketTimeout(ATTEMPT_LIMIT)
): DynamoDbClient {
    val client = DynamoDbClient.builder()
        .region(Region.of(settings.region))
        .credentialsProvider(credentials)
        .httpClientBuilder(OnlyWhileWaitedFor(http))
        .overrideConfiguration { config ->
            config.apiCallTimeout(CALL_LIMIT)
                .apiCallAttemptTimeout(ATTEMPT_LIMIT)
                .retryStrategy { it.maxAttempts(MAX_ATTEMPTS) }
        }
    if (settings.endpoint.isNotEmpty()) client.endpointOverride(URI.create(settings.endpoint))
    return client.build()
}
