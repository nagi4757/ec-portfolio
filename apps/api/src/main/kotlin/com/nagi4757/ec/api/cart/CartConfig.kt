package com.nagi4757.ec.api.cart

import com.nagi4757.ec.api.cart.application.CartTimeLimit
import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.cart.infra.RedisCartRepository
import com.nagi4757.ec.api.cart.infra.dynamodb.DynamoDbCartRepository
import com.nagi4757.ec.api.cart.infra.dynamodb.cartDynamoDbClient
import com.nagi4757.ec.api.common.security.cognito.CognitoSecurityConfig.Companion.DEPLOYED_PROFILES
import org.springframework.beans.factory.ObjectProvider
import org.springframework.boot.context.properties.EnableConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.core.env.Environment
import org.springframework.data.redis.core.StringRedisTemplate
import software.amazon.awssdk.auth.credentials.AwsCredentialsProvider

/**
 * The cart's store (#230): Valkey, or DynamoDB with the credentials every AWS feature
 * of the API shares (AwsCredentialsConfig). The start-up calls neither. Readiness does
 * not look at DynamoDB, so its failure stops the cart and nothing else.
 */
@Configuration(proxyBeanMethods = false)
@EnableConfigurationProperties(CartProperties::class)
class CartConfig {
    @Bean
    fun cartTimeLimit(): CartTimeLimit = CartTimeLimit()

    @Bean
    fun cartRepository(
        properties: CartProperties,
        timeLimit: CartTimeLimit,
        redis: StringRedisTemplate,
        credentials: ObjectProvider<AwsCredentialsProvider>,
        environment: Environment
    ): CartRepository {
        if (properties.store == CartProperties.VALKEY) return RedisCartRepository(redis)
        val settings = properties.validatedDynamoDb(deployed = environment.acceptsProfiles(DEPLOYED_PROFILES))
        return DynamoDbCartRepository(cartDynamoDbClient(settings, credentials.getObject()), settings.table, timeLimit)
    }
}
