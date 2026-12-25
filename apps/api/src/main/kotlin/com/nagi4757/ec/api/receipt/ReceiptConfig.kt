package com.nagi4757.ec.api.receipt

import com.nagi4757.ec.api.common.security.cognito.CognitoSecurityConfig.Companion.DEPLOYED_PROFILES
import com.nagi4757.ec.api.receipt.application.ReceiptRenderer
import com.nagi4757.ec.api.receipt.application.ReceiptStorage
import com.nagi4757.ec.api.receipt.infra.pdf.PdfBoxReceiptRenderer
import com.nagi4757.ec.api.receipt.infra.s3.S3ReceiptStorage
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.boot.context.properties.EnableConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.core.env.Environment
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider
import software.amazon.awssdk.core.client.config.ClientOverrideConfiguration
import software.amazon.awssdk.regions.Region
import software.amazon.awssdk.services.s3.S3Client
import software.amazon.awssdk.services.s3.S3Configuration
import software.amazon.awssdk.services.s3.presigner.S3Presigner
import java.net.URI
import java.time.Duration

/**
 * Receipts (#229). `app.receipt.storage` is `none` by default: no [ReceiptStorage]
 * exists and no receipt is offered. `s3` stores them in a private bucket with the
 * credentials every AWS feature of the API shares (AwsCredentialsConfig).
 */
@Configuration(proxyBeanMethods = false)
@EnableConfigurationProperties(ReceiptProperties::class)
class ReceiptConfig {
    @Bean
    fun receiptRenderer(): ReceiptRenderer = PdfBoxReceiptRenderer()

    @Bean(destroyMethod = "close")
    @ConditionalOnProperty(prefix = "app.receipt", name = ["storage"], havingValue = ReceiptProperties.S3)
    fun receiptStorage(
        properties: ReceiptProperties,
        credentials: AwsCredentialsProvider,
        environment: Environment
    ): ReceiptStorage {
        val s3 = properties.validatedS3(deployed = environment.acceptsProfiles(DEPLOYED_PROFILES))
        val region = Region.of(s3.region)
        val client = S3Client.builder().region(region).credentialsProvider(credentials).overrideConfiguration(TIMEOUTS)
        val presigner = S3Presigner.builder().region(region).credentialsProvider(credentials)
        if (s3.endpoint.isNotEmpty()) {
            // A local S3-compatible container has no host name per bucket.
            val endpoint = URI.create(s3.endpoint)
            client.endpointOverride(endpoint).forcePathStyle(true)
            presigner.endpointOverride(endpoint)
                .serviceConfiguration(S3Configuration.builder().pathStyleAccessEnabled(true).build())
        }
        return S3ReceiptStorage(client.build(), presigner.build(), s3.bucket)
    }

    private companion object {
        /** A receipt makes at most two calls, so a member waits about 5 seconds for a storage that does not answer. */
        val TIMEOUTS: ClientOverrideConfiguration = ClientOverrideConfiguration.builder()
            .apiCallAttemptTimeout(Duration.ofSeconds(2))
            .apiCallTimeout(S3ReceiptStorage.CALL_LIMIT)
            .build()
    }
}
