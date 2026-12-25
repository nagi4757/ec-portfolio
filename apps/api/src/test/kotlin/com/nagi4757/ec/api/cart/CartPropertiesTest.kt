package com.nagi4757.ec.api.cart

import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.cart.infra.RedisCartRepository
import com.nagi4757.ec.api.cart.infra.dynamodb.DynamoDbCartRepository
import com.nagi4757.ec.api.common.aws.AwsCredentialsConfig
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.CsvSource
import org.junit.jupiter.params.provider.ValueSource
import org.mockito.Mockito.mock
import org.springframework.boot.test.context.runner.ApplicationContextRunner
import org.springframework.data.redis.core.StringRedisTemplate
import java.util.function.Supplier

/** What starts and what does not. No call reaches DynamoDB: a client is only built. */
class CartPropertiesTest {
    private val runner = ApplicationContextRunner()
        .withUserConfiguration(AwsCredentialsConfig::class.java, CartConfig::class.java)
        .withBean(StringRedisTemplate::class.java, Supplier { mock(StringRedisTemplate::class.java) })

    private fun dynamoDb(table: String = "cart-test", region: String = "ap-northeast-1") =
        runner.withPropertyValues("app.cart.store=dynamodb", "app.cart.dynamodb.table=$table", "app.cart.dynamodb.region=$region")

    @Test
    fun `carts stay in Valkey by default, without any AWS setting`() {
        runner.run { assertThat(it.getBean(CartRepository::class.java)).isInstanceOf(RedisCartRepository::class.java) }
    }

    @ParameterizedTest
    @ValueSource(strings = ["", "Valkey", "redis", "DynamoDB"])
    fun `a store that is empty or unknown stops the start-up`(value: String) {
        runner.withPropertyValues("app.cart.store=$value")
            .run { assertThat(it).hasFailed().failure.rootCause().hasMessageContaining("app.cart.store") }
    }

    @ParameterizedTest
    @ValueSource(strings = ["container", "file"])
    fun `dynamodb starts without looking for credentials`(source: String) {
        dynamoDb().withPropertyValues("spring.profiles.active=demo", "app.aws.credentials=$source")
            .run { assertThat(it.getBean(CartRepository::class.java)).isInstanceOf(DynamoDbCartRepository::class.java) }
    }

    @ParameterizedTest
    @CsvSource("'',ap-northeast-1,table", "a/b,ap-northeast-1,table", "cart-test,'',region", "cart-test,tokyo,region")
    fun `dynamodb without a valid table and region stops the start-up`(table: String, region: String, setting: String) {
        dynamoDb(table, region).withPropertyValues("app.aws.credentials=container")
            .run { assertThat(it).hasFailed().failure.rootCause().hasMessageContaining("app.cart.dynamodb.$setting") }
    }

    @Test
    fun `dynamodb without a source of credentials stops the start-up`() {
        dynamoDb().run { assertThat(it).hasFailed().failure.rootCause().hasMessageContaining("app.aws.credentials") }
    }

    @ParameterizedTest
    @ValueSource(strings = ["demo", "prod"])
    fun `a deployed profile refuses another endpoint`(profile: String) {
        dynamoDb().withPropertyValues(
            "spring.profiles.active=$profile", "app.aws.credentials=container", "app.cart.dynamodb.endpoint=http://127.0.0.1:8000"
        ).run { assertThat(it).hasFailed().failure.rootCause().hasMessageContaining("app.cart.dynamodb.endpoint") }
    }
}
