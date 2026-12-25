package com.nagi4757.ec.api.common.aws

import org.springframework.mock.env.MockEnvironment
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider
import java.net.InetAddress
import java.net.ServerSocket

/** The API's own credentials bean for a task role whose endpoint accepts connections and never answers. */
fun <T> withSilentTaskRole(block: (AwsCredentialsProvider) -> T): T =
    ServerSocket(0, 50, InetAddress.getLoopbackAddress()).use { silent ->
        val settings = mapOf(
            "aws.containerServiceEndpoint" to "http://127.0.0.1:${silent.localPort}",
            "aws.containerCredentialsPath" to "/v2/credentials/test"
        )
        try {
            settings.forEach(System::setProperty)
            block(AwsCredentialsConfig().awsCredentialsProvider(AwsProperties(AwsProperties.CONTAINER), MockEnvironment()))
        } finally {
            settings.keys.forEach(System::clearProperty)
        }
    }
