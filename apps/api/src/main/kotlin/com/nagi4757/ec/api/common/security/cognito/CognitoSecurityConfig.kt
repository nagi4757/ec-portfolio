package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.auth.application.UserIdentityService
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.boot.context.properties.EnableConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.context.annotation.Lazy
import org.springframework.core.env.Environment
import org.springframework.core.env.Profiles
import org.springframework.web.client.RestClient

/**
 * The Cognito sign-in path, present only when `app.auth.cognito.enabled=true`
 * (default false). Without it, the API accepts only the legacy HS256 tokens,
 * exactly as before.
 */
@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(prefix = "app.auth.cognito", name = ["enabled"], havingValue = "true")
@EnableConfigurationProperties(CognitoProperties::class)
class CognitoSecurityConfig {
    @Bean
    @Lazy(false)
    fun cognitoAuthenticator(
        properties: CognitoProperties,
        userIdentityService: UserIdentityService,
        environment: Environment
    ): CognitoAuthenticator {
        properties.validate(deployed = environment.acceptsProfiles(DEPLOYED_PROFILES))
        return CognitoAuthenticator(
            properties = properties,
            decoder = CognitoAccessTokenDecoder.create(properties),
            userIdentityService = userIdentityService
        )
    }

    /** Its address was checked by [CognitoProperties.validate] in [cognitoAuthenticator]. */
    @Bean
    fun cognitoUserInfoClient(
        properties: CognitoProperties,
        cognitoAuthenticator: CognitoAuthenticator,
        restClientBuilder: RestClient.Builder
    ): CognitoUserInfoClient = CognitoUserInfoClient(properties.resolvedUserInfoUri, restClientBuilder)

    companion object {
        val DEPLOYED_PROFILES: Profiles = Profiles.of("demo | prod")
    }
}
