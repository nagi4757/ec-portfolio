package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.springframework.boot.test.context.runner.ApplicationContextRunner

/**
 * The PAY.JP client exists only when asked for, and only with a test key.
 */
class PayjpConfigTest {
    private val runner = ApplicationContextRunner().withUserConfiguration(PayjpConfig::class.java)

    @Test
    fun `nothing is bound with the mock provider or without a provider`() {
        runner.withPropertyValues("app.payment.provider=mock").run { context ->
            assertThat(context).doesNotHaveBean(PaymentFlowProvider::class.java)
        }
        runner.run { context ->
            assertThat(context).doesNotHaveBean(PaymentFlowProvider::class.java)
        }
    }

    @Test
    fun `binds the client for payjp with a test secret key`() {
        runner.withPropertyValues("app.payment.provider=payjp", "app.payment.payjp.secret-key=$TEST_KEY").run { context ->
            assertThat(context).hasSingleBean(PaymentFlowProvider::class.java)
            assertThat(context.getBean(PaymentFlowProvider::class.java).liveMode).isFalse()
        }
    }

    @Test
    fun `refuses a live key, live mode, a malformed key and a missing key, without printing the key`() {
        val refused = listOf(
            listOf("app.payment.payjp.secret-key=$LIVE_KEY"),
            listOf("app.payment.payjp.secret-key=$TEST_KEY", "app.payment.payjp.mode=live"),
            listOf("app.payment.payjp.secret-key=pk_test_abc"),
            emptyList()
        )
        refused.forEach { properties ->
            runner.withPropertyValues("app.payment.provider=payjp", *properties.toTypedArray()).run { context ->
                assertThat(context).hasFailed()
                val message = generateSequence(context.startupFailure) { it.cause }.joinToString(" | ") { it.message.orEmpty() }
                assertThat(message).contains("app.payment.payjp").doesNotContain(LIVE_KEY).doesNotContain(TEST_KEY)
            }
        }
    }

    @Test
    fun `the properties never print the key`() {
        assertThat(PayjpProperties(secretKey = TEST_KEY).toString()).doesNotContain(TEST_KEY)
    }

    private companion object {
        // Shaped like keys, valid for nothing. Split so that no secret scanner
        // mistakes the source for a leaked key.
        const val TEST_KEY = "sk_" + "test_configtestdummy"
        const val LIVE_KEY = "sk_" + "live_configtestdummy"
    }
}
