package com.nagi4757.ec.api.receipt

import com.nagi4757.ec.api.common.aws.AwsCredentialsConfig
import com.nagi4757.ec.api.receipt.application.ReceiptStorage
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.CsvSource
import org.junit.jupiter.params.provider.ValueSource
import org.springframework.boot.test.context.runner.ApplicationContextRunner

/** What starts and what does not. No call reaches S3: a client is only built. */
class ReceiptPropertiesTest {
    private val runner = ApplicationContextRunner().withUserConfiguration(AwsCredentialsConfig::class.java, ReceiptConfig::class.java)

    @Test
    fun `receipts are off by default`() {
        runner.run { assertThat(it).hasNotFailed().doesNotHaveBean(ReceiptStorage::class.java) }
    }

    @ParameterizedTest
    @ValueSource(strings = ["", "S3", "gcs", "true"])
    fun `a storage that is empty or unknown stops the start-up`(value: String) {
        runner.withPropertyValues("app.receipt.storage=$value").run { assertThat(it).hasFailed() }
    }

    @Test
    fun `s3 starts with a bucket and a region`() {
        s3().withPropertyValues("app.aws.credentials=container")
            .run { assertThat(it).hasNotFailed().hasSingleBean(ReceiptStorage::class.java) }
    }

    @ParameterizedTest
    @CsvSource("'',ap-northeast-1", "receipts-test,''", "Receipts_Test,ap-northeast-1", "receipts-test,tokyo")
    fun `s3 without a valid bucket and region stops the start-up`(bucket: String, region: String) {
        s3(bucket, region).withPropertyValues("app.aws.credentials=container").run { assertThat(it).hasFailed() }
    }

    @ParameterizedTest
    @ValueSource(strings = ["demo", "prod"])
    fun `a deployed profile refuses another endpoint`(profile: String) {
        s3().withPropertyValues(
            "spring.profiles.active=$profile", "app.aws.credentials=container", "app.receipt.s3.endpoint=http://127.0.0.1:7070"
        ).run { assertThat(it).hasFailed().failure.rootCause().hasMessageContaining("app.receipt.s3.endpoint") }
    }

    @ParameterizedTest
    @ValueSource(strings = ["", "default", "Container", "env"])
    fun `s3 without a known source of credentials stops the start-up`(source: String) {
        s3().run { assertThat(it).hasFailed().failure.rootCause().hasMessageContaining("app.aws.credentials") }
        s3().withPropertyValues("app.aws.credentials=$source")
            .run { assertThat(it).hasFailed().failure.rootCause().hasMessageContaining("app.aws.credentials") }
    }

    @Test
    fun `without a feature that uses AWS the source of credentials is not asked for`() {
        runner.withPropertyValues("app.receipt.storage=none", "app.aws.credentials=").run { assertThat(it).hasNotFailed() }
    }

    @ParameterizedTest
    @ValueSource(strings = ["demo", "prod"])
    fun `a deployed profile reads the credentials file at its fixed path only`(profile: String) {
        val deployed = s3().withPropertyValues("spring.profiles.active=$profile", "app.aws.credentials=file")

        // The file does not exist here: its absence never stops the start-up.
        deployed.run { assertThat(it).hasNotFailed().hasSingleBean(ReceiptStorage::class.java) }
        deployed.withPropertyValues("app.aws.credentials-file=/tmp/credentials.json")
            .run { assertThat(it).hasFailed().failure.rootCause().hasMessageContaining("app.aws.credentials-file") }
    }

    private fun s3(bucket: String = "receipts-test", region: String = "ap-northeast-1") =
        runner.withPropertyValues("app.receipt.storage=s3", "app.receipt.s3.bucket=$bucket", "app.receipt.s3.region=$region")
}
