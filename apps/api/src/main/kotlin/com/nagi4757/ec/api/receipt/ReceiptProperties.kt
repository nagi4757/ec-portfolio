package com.nagi4757.ec.api.receipt

import org.springframework.boot.context.properties.ConfigurationProperties

/**
 * @property storage `none` (no receipts) or `s3`. Anything else, an empty value
 *   included, stops the start-up: a setting that was lost never reads as "off".
 */
@ConfigurationProperties("app.receipt")
data class ReceiptProperties(
    val storage: String = NONE,
    val s3: S3Settings = S3Settings()
) {
    /** @property endpoint a local S3-compatible container, for development and tests only; empty: Amazon S3. */
    data class S3Settings(
        val bucket: String = "",
        val region: String = "",
        val endpoint: String = ""
    )

    init {
        check(storage == NONE || storage == S3) { "app.receipt.storage must be '$NONE' or '$S3'" }
    }

    /** @param deployed whether a deployed profile (`demo`, `prod`) is active. */
    fun validatedS3(deployed: Boolean): S3Settings {
        check(BUCKET.matches(s3.bucket)) { "app.receipt.s3.bucket must be a bucket name" }
        check(REGION.matches(s3.region)) { "app.receipt.s3.region must be an AWS region" }
        check(s3.endpoint.isEmpty() || !deployed) { "app.receipt.s3.endpoint is for local containers only" }
        return s3
    }

    companion object {
        const val NONE = "none"
        const val S3 = "s3"
        private val BUCKET = Regex("[a-z0-9][a-z0-9-]{1,61}[a-z0-9]")
        private val REGION = Regex("[a-z]{2}(-[a-z]+)+-[0-9]")
    }
}
