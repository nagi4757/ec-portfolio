package com.nagi4757.ec.api.receipt

import com.nagi4757.ec.api.common.aws.StuckNameLookup
import com.nagi4757.ec.api.common.aws.withSilentTaskRole
import com.nagi4757.ec.api.receipt.application.ReceiptStorage
import com.nagi4757.ec.api.receipt.application.ReceiptStorageException
import com.nagi4757.ec.api.receipt.infra.s3.S3ReceiptStorage
import org.assertj.core.api.Assertions.assertThat
import org.assertj.core.api.Assertions.assertThatThrownBy
import org.junit.jupiter.api.Test
import org.springframework.mock.env.MockEnvironment
import software.amazon.awssdk.auth.credentials.AwsBasicCredentials
import software.amazon.awssdk.auth.credentials.StaticCredentialsProvider
import software.amazon.awssdk.regions.Region
import software.amazon.awssdk.services.s3.S3Client
import software.amazon.awssdk.services.s3.presigner.S3Presigner
import kotlin.system.measureTimeMillis

/** An operation takes 2.5 seconds at most. The waits here take five seconds or more when they are left alone. */
class ReceiptTimeLimitTest {
    private val properties =
        ReceiptProperties(ReceiptProperties.S3, ReceiptProperties.S3Settings("receipts-test", "ap-northeast-1"))

    @Test
    fun `the wait for credentials that never come ends with the operation, a link included`() {
        withSilentTaskRole { taskRole ->
            val storage = ReceiptConfig().receiptStorage(properties, taskRole, MockEnvironment())

            assertEndsInTime(storage) { exists(KEY) }
            assertEndsInTime(storage) { link(KEY, "receipt.pdf") }
        }
    }

    @Test
    fun `a name lookup that gets no answer ends with the operation`() {
        val region = Region.AP_NORTHEAST_1
        val credentials = StaticCredentialsProvider.create(AwsBasicCredentials.create("key", "secret"))
        val client = S3Client.builder().region(region).credentialsProvider(credentials).httpClientBuilder(StuckNameLookup().http())
            .overrideConfiguration { it.apiCallTimeout(S3ReceiptStorage.CALL_LIMIT) }.build()
        val storage = S3ReceiptStorage(client, S3Presigner.builder().region(region).credentialsProvider(credentials).build(), "receipts-test")

        assertEndsInTime(storage) { exists(KEY) }
        assertEndsInTime(storage) { storeIfAbsent(KEY, ByteArray(1)) }
    }

    private fun assertEndsInTime(storage: ReceiptStorage, operation: ReceiptStorage.() -> Unit) {
        val millis = measureTimeMillis {
            assertThatThrownBy { storage.operation() }.isInstanceOf(ReceiptStorageException::class.java)
        }
        assertThat(millis).isBetween(2_400, 3_500)
        // Left over, it would break the next thing this request thread waits for.
        assertThat(Thread.interrupted()).isFalse()
    }

    private companion object {
        const val KEY = "receipts/1.pdf"
    }
}
