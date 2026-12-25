package com.nagi4757.ec.api.integration

import com.nagi4757.ec.api.cart.domain.repository.CartRepository
import com.nagi4757.ec.api.cart.infra.RedisCartRepository
import org.junit.jupiter.api.AfterAll
import org.junit.jupiter.api.Tag
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory
import org.springframework.data.redis.core.StringRedisTemplate
import org.testcontainers.containers.GenericContainer
import org.testcontainers.junit.jupiter.Container
import org.testcontainers.junit.jupiter.Testcontainers

@Tag("integration")
@Testcontainers
class ValkeyCartRepositoryIntegrationTest : CartRepositoryContract() {
    override val carts: CartRepository get() = REPOSITORY

    companion object {
        @Container
        @JvmField
        val redis = GenericContainer<Nothing>("redis:7").apply { withExposedPorts(6379) }

        private val CONNECTIONS by lazy {
            LettuceConnectionFactory(redis.host, redis.getMappedPort(6379)).apply {
                afterPropertiesSet()
                start()
            }
        }
        private val REPOSITORY by lazy { RedisCartRepository(StringRedisTemplate(CONNECTIONS)) }

        @JvmStatic
        @AfterAll
        fun disconnect() = CONNECTIONS.destroy()
    }
}
