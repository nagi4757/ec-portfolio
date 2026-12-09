package com.nagi4757.ec.api.common.security.cognito

import com.nagi4757.ec.api.auth.application.UserIdentityService
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.boot.context.properties.EnableConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.context.annotation.Lazy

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
        userIdentityService: UserIdentityService
    ): CognitoAuthenticator {
        properties.validate()
        return CognitoAuthenticator(
            properties = properties,
            decoder = CognitoAccessTokenDecoder.create(properties),
            userIdentityService = userIdentityService
        )
    }
}
