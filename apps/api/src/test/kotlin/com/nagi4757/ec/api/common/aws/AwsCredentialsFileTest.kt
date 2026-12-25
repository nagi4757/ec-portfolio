package com.nagi4757.ec.api.common.aws

import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.ValueSource
import software.amazon.awssdk.auth.credentials.AwsSessionCredentials
import software.amazon.awssdk.core.exception.SdkClientException
import java.nio.file.Files
import java.nio.file.Path
import java.nio.file.StandardCopyOption
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset

class AwsCredentialsFileTest {
    @TempDir
    lateinit var directory: Path

    private var now = Instant.parse("2026-12-24T01:00:00Z")
    private val file: Path get() = directory.resolve("credentials.json")
    private val provider by lazy { AwsCredentialsFile(file, MovableClock()) }

    private inner class MovableClock : Clock() {
        override fun instant(): Instant = now
        override fun getZone(): ZoneId = ZoneOffset.UTC
        override fun withZone(zone: ZoneId): Clock = this
    }

    private fun write(key: String, expiration: String = "2026-12-24T02:00:00+00:00") {
        val next = Files.writeString(
            directory.resolve("next"),
            """{"AccessKeyId":"$key","SecretAccessKey":"secret-$key","SessionToken":"token-$key","Expiration":"$expiration"}"""
        )
        Files.move(next, file, StandardCopyOption.ATOMIC_MOVE)
    }

    private fun refusal(): String {
        val failure = runCatching { provider.resolveCredentials() }.exceptionOrNull()
        assertThat(failure).isInstanceOf(SdkClientException::class.java).hasNoCause()
        return requireNotNull(failure?.message)
    }

    @Test
    fun `a file that appears after the start is used`() {
        assertThat(refusal()).contains("cannot be read (NoSuchFileException)")

        write("first")

        val credentials = provider.resolveCredentials() as AwsSessionCredentials
        assertThat(credentials.accessKeyId()).isEqualTo("first")
        assertThat(credentials.secretAccessKey()).isEqualTo("secret-first")
        assertThat(credentials.sessionToken()).isEqualTo("token-first")
        assertThat(credentials.expirationTime()).hasValue(Instant.parse("2026-12-24T02:00:00Z"))
    }

    @Test
    fun `a replaced file is used at once, also within the same second and of the same size`() {
        write("aaa")
        val modified = Files.getLastModifiedTime(file)
        assertThat(provider.resolveCredentials().accessKeyId()).isEqualTo("aaa")

        write("bbb")
        Files.setLastModifiedTime(file, modified)

        assertThat(provider.resolveCredentials().accessKeyId()).isEqualTo("bbb")
    }

    @Test
    fun `expired credentials are refused until the file is renewed`() {
        write("first")
        now += Duration.ofHours(1)
        assertThat(refusal()).contains("expired at 2026-12-24T02:00:00Z")

        write("second", expiration = "2026-12-24T12:00:00+09:00")

        assertThat(provider.resolveCredentials().accessKeyId()).isEqualTo("second")
    }

    @ParameterizedTest
    @ValueSource(
        strings = [
            "", "[]", "hidden-value", """{"AccessKeyId":"hidden-value"""",
            """{"AccessKeyId":"hidden-value","SecretAccessKey":"hidden-value","Expiration":"2026-12-24T02:00:00Z"}""",
            """{"AccessKeyId":"hidden-value","SecretAccessKey":"hidden-value","SessionToken":"hidden-value"}""",
            """{"AccessKeyId":"hidden-value","SecretAccessKey":"hidden-value","SessionToken":"hidden-value","Expiration":"hidden-value"}""",
            """{"AccessKeyId":"","SecretAccessKey":"hidden-value","SessionToken":"hidden-value","Expiration":"2026-12-24T02:00:00Z"}"""
        ]
    )
    fun `an incomplete file is refused without quoting it`(content: String) {
        Files.writeString(file, content)

        assertThat(refusal()).startsWith("The AWS credentials file ").doesNotContain("hidden")
    }
}
