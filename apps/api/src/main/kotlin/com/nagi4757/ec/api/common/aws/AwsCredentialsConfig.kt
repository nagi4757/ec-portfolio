package com.nagi4757.ec.api.common.aws

import com.nagi4757.ec.api.common.security.cognito.CognitoSecurityConfig.Companion.DEPLOYED_PROFILES
import org.springframework.boot.context.properties.ConfigurationProperties
import org.springframework.boot.context.properties.EnableConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.context.annotation.Lazy
import org.springframework.core.env.Environment
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider
import software.amazon.awssdk.auth.credentials.ContainerCredentialsProvider
import java.nio.file.Path

/**
 * @property credentials where the API's AWS credentials come from: `container` (the
 *   ECS task role, on the Spot host) or `file` ([AwsCredentialsFile], on the
 *   On-Demand host and in local tests). Required as soon as a feature calls AWS.
 * @property credentialsFile another path for that file, for local tests only; empty
 *   means [DEFAULT_CREDENTIALS_FILE].
 */
@ConfigurationProperties("app.aws")
data class AwsProperties(
    val credentials: String = "",
    val credentialsFile: String = ""
) {
    companion object {
        const val CONTAINER = "container"
        const val FILE = "file"
        const val DEFAULT_CREDENTIALS_FILE = "/run/ec-portfolio/api-credentials/credentials.json"
    }
}

/**
 * The one source of AWS credentials for every feature of the API that calls AWS.
 *
 * Which one is a setting, never the SDK's default search: that search remembers a
 * file that was missing at the start until the process restarts, and ends at the
 * instance metadata service, which the API must not use.
 *
 * The bean is lazy. A feature that is on injects it, and a missing or unknown
 * `app.aws.credentials` then stops the start-up; with no such feature it is never
 * created and the setting may be absent. Creating it reads no credentials: when they
 * are absent or expired the API starts, and only the calls that need them fail.
 */
@Configuration(proxyBeanMethods = false)
@EnableConfigurationProperties(AwsProperties::class)
class AwsCredentialsConfig {
    @Bean
    @Lazy
    fun awsCredentialsProvider(properties: AwsProperties, environment: Environment): AwsCredentialsProvider =
        when (properties.credentials) {
            AwsProperties.CONTAINER -> {
                check(properties.credentialsFile.isEmpty()) { "app.aws.credentials-file needs app.aws.credentials=file" }
                ContainerCredentialsProvider.create()
            }
            AwsProperties.FILE -> {
                check(properties.credentialsFile.isEmpty() || !environment.acceptsProfiles(DEPLOYED_PROFILES)) {
                    "app.aws.credentials-file is for local tests only"
                }
                AwsCredentialsFile(Path.of(properties.credentialsFile.ifEmpty { AwsProperties.DEFAULT_CREDENTIALS_FILE }))
            }
            else -> error("app.aws.credentials must be 'container' or 'file' when a feature uses AWS")
        }
}
