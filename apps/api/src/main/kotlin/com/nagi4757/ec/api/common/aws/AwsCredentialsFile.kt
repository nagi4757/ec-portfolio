package com.nagi4757.ec.api.common.aws

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.ObjectMapper
import software.amazon.awssdk.auth.credentials.AwsCredentials
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider
import software.amazon.awssdk.auth.credentials.AwsSessionCredentials
import software.amazon.awssdk.core.exception.SdkClientException
import java.io.IOException
import java.nio.file.Files
import java.nio.file.Path
import java.time.Clock
import java.time.DateTimeException
import java.time.Instant
import java.time.OffsetDateTime

/**
 * Short-lived credentials that a process outside the API writes to [path] and renews
 * there: the `Credentials` object of `aws sts assume-role --output json`, with
 * `AccessKeyId`, `SecretAccessKey`, `SessionToken` and `Expiration`. All four are
 * required, so a permanent access key is refused.
 *
 * The file is read for every AWS call, which is a small local read next to a network
 * call. A file that appears late, is replaced or expires therefore takes effect on
 * the next call, with no state here that could be out of date.
 *
 * The writer must replace the file by a rename, and a container must mount its
 * directory: a mounted single file keeps showing the one that was replaced.
 *
 * Failures are [SdkClientException]s like every other failure to call AWS. They never
 * carry the content of the file, nor the parser's exception, which can quote it.
 */
class AwsCredentialsFile(
    private val path: Path,
    private val clock: Clock = Clock.systemUTC()
) : AwsCredentialsProvider {
    override fun resolveCredentials(): AwsCredentials {
        val root = read()
        val expiration = expirationOf(root)
        if (!clock.instant().isBefore(expiration)) throw unusable("expired at $expiration")
        return AwsSessionCredentials.builder()
            .accessKeyId(required(root, "AccessKeyId"))
            .secretAccessKey(required(root, "SecretAccessKey"))
            .sessionToken(required(root, "SessionToken"))
            .expirationTime(expiration)
            .build()
    }

    private fun read(): JsonNode {
        val content = try {
            Files.readAllBytes(path)
        } catch (e: IOException) {
            throw unusable("cannot be read (${e.javaClass.simpleName})")
        }
        return try {
            JSON.readTree(content)
        } catch (e: IOException) {
            throw unusable("is not JSON")
        }
    }

    private fun expirationOf(root: JsonNode): Instant =
        try {
            OffsetDateTime.parse(required(root, "Expiration")).toInstant()
        } catch (e: DateTimeException) {
            throw unusable("has no valid Expiration")
        }

    private fun required(root: JsonNode, field: String): String =
        root.path(field).takeIf { it.isTextual }?.textValue()?.takeIf { it.isNotBlank() } ?: throw unusable("has no $field")

    private fun unusable(reason: String): SdkClientException = SdkClientException.create("The AWS credentials file $reason")

    private companion object {
        val JSON = ObjectMapper()
    }
}
