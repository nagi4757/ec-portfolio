package com.nagi4757.ec.api.receipt.infra.s3

import com.nagi4757.ec.api.common.aws.AwsCalls
import com.nagi4757.ec.api.receipt.application.ReceiptLink
import com.nagi4757.ec.api.receipt.application.ReceiptStorage
import com.nagi4757.ec.api.receipt.application.ReceiptStorageException
import software.amazon.awssdk.awscore.exception.AwsServiceException
import software.amazon.awssdk.core.exception.SdkException
import software.amazon.awssdk.core.sync.RequestBody
import software.amazon.awssdk.services.s3.S3Client
import software.amazon.awssdk.services.s3.model.NoSuchKeyException
import software.amazon.awssdk.services.s3.presigner.S3Presigner
import java.time.Duration

/**
 * [ReceiptStorage] in one private S3 bucket. The role needs `s3:GetObject` and
 * `s3:PutObject` on `receipts/` and `s3:ListBucket` on the bucket: without the last
 * one S3 answers 403, not 404, for a key that does not exist, and a 403 is a failure
 * here. Objects are deleted by the bucket's lifecycle rule, never by the API.
 *
 * Each operation ends within [CALL_LIMIT]. That includes a link: signing calls nothing,
 * but it can wait for credentials, and the presigner has no limit of its own.
 */
class S3ReceiptStorage(
    private val client: S3Client,
    private val presigner: S3Presigner,
    private val bucket: String,
    private val linkLifetime: Duration = Duration.ofMinutes(5)
) : ReceiptStorage, AutoCloseable {
    private val calls = AwsCalls("receipts-s3")

    override fun exists(key: String): Boolean = calling("HeadObject") { isStored(key) }

    private fun isStored(key: String): Boolean =
        try {
            client.headObject { it.bucket(bucket).key(key) }
            true
        } catch (e: NoSuchKeyException) {
            false
        }

    override fun storeIfAbsent(key: String, pdf: ByteArray) {
        calling("PutObject") {
            try {
                client.putObject({ it.bucket(bucket).key(key).contentType(PDF).ifNoneMatch("*") }, RequestBody.fromBytes(pdf))
            } catch (e: AwsServiceException) {
                // 412: stored already. 409: another request is storing it; if it did, that one is as good.
                if (e.statusCode() != 412 && !(e.statusCode() == 409 && isStored(key))) throw e
            }
        }
    }

    override fun link(key: String, fileName: String): ReceiptLink =
        calling("GetObject link") {
            val signed = presigner.presignGetObject { presign ->
                presign.signatureDuration(linkLifetime).getObjectRequest {
                    it.bucket(bucket).key(key)
                        .responseContentType(PDF)
                        .responseContentDisposition("attachment; filename=\"$fileName\"")
                }
            }
            ReceiptLink(signed.url().toString(), signed.expiration())
        }

    override fun close() {
        calls.close()
        client.close()
        presigner.close()
    }

    /** The operation and the AWS error code or HTTP status (a HEAD has no code), or the client-side exception type. */
    private fun <T> calling(operation: String, block: () -> T): T =
        try {
            calls.within(CALL_LIMIT, block)
        } catch (e: SdkException) {
            val service = e as? AwsServiceException
            val code = service?.awsErrorDetails()?.errorCode()?.ifEmpty { null }
                ?: service?.let { "HTTP ${it.statusCode()}" } ?: e.javaClass.simpleName
            throw ReceiptStorageException("$operation failed: $code")
        }

    companion object {
        /** The longest one operation may take, its retries included. */
        val CALL_LIMIT: Duration = Duration.ofMillis(2500)

        private const val PDF = "application/pdf"
    }
}
