package com.nagi4757.ec.api.payment.infra

import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.PaymentGateway
import com.nagi4757.ec.api.payment.infra.payjp.PayjpConfig
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.mockito.Mockito.mock
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.boot.test.context.runner.ApplicationContextRunner
import org.springframework.data.redis.core.StringRedisTemplate

/**
 * A gateway that approves payments on request must never be reachable by accident.
 * These tests pin the binding to explicit configuration.
 */
class PaymentGatewayConfigTest {
    // The PAY.JP call limiter's Valkey template; never reached by these tests.
    private val runner = ApplicationContextRunner()
        .withUserConfiguration(PaymentGatewayConfig::class.java)
        .withBean(StringRedisTemplate::class.java, { mock(StringRedisTemplate::class.java) })

    @Test
    fun `binds the mock gateway only when the provider is explicitly set to mock`() {
        runner.withPropertyValues("app.payment.provider=mock").run { context ->
            assertThat(context).hasSingleBean(PaymentGateway::class.java)
            assertThat(context.getBean(PaymentGateway::class.java)).isInstanceOf(MockPaymentGateway::class.java)
        }
    }

    @Test
    fun `fails to start when no payment provider is configured`() {
        // The important case: a forgotten property must stop the application rather
        // than silently fall back to a gateway that takes no money.
        runner.run { context ->
            assertThat(context).hasFailed()
            assertThat(context.startupFailure)
                .hasRootCauseMessage(
                    "No PaymentGateway is configured. Set app.payment.provider=mock to use the " +
                        "deterministic mock gateway, or register a real PaymentGateway bean. " +
                        "Checkout will not start without one."
                )
        }
    }

    @Test
    fun `fails to start when the provider is set to something unknown`() {
        runner.withPropertyValues("app.payment.provider=stripe").run { context ->
            assertThat(context).hasFailed()
            assertThat(context.startupFailure).rootCause()
                .hasMessageContaining("No PaymentGateway is configured")
        }
    }

    @Test
    fun `with payjp the PAY_JP client is required instead, and no gateway is bound`() {
        runner.withPropertyValues("app.payment.provider=payjp").run { context ->
            assertThat(context).hasFailed()
            assertThat(context.startupFailure).rootCause()
                .hasMessageContaining("no PAY.JP payment flow provider is configured")
        }

        runner.withUserConfiguration(PayjpConfig::class.java)
            .withInitializer { it.environment.setActiveProfiles("local") }
            .withPropertyValues(
                "app.payment.provider=payjp",
                "app.payment.payjp.local-test-enabled=true",
                "app.payment.payjp.secret-key=" + "sk_" + "test_gatewaytestdummy",
                "app.payment.payjp.public-key=" + "pk_" + "test_gatewaytestdummy"
            )
            .run { context ->
                assertThat(context).hasNotFailed()
                assertThat(context).doesNotHaveBean(PaymentGateway::class.java)
                assertThat(context).hasSingleBean(PaymentFlowProvider::class.java)
                assertThat(context).hasSingleBean(PaymentGatewayPresenceCheck::class.java)
            }
    }

    @Test
    fun `with payjp, the demo profile does not start without its own switch`() {
        runner.withUserConfiguration(PayjpConfig::class.java)
            .withInitializer { it.environment.setActiveProfiles("demo") }
            .withPropertyValues(
                "app.payment.provider=payjp",
                "app.payment.payjp.local-test-enabled=true",
                "app.payment.payjp.secret-key=" + "sk_" + "test_gatewaytestdummy",
                "app.payment.payjp.public-key=" + "pk_" + "test_gatewaytestdummy"
            )
            .run { context ->
                assertThat(context).hasFailed()
                assertThat(generateSequence(context.startupFailure) { it.cause }.joinToString { it.message.orEmpty() })
                    .contains("not enabled for the demo profile without app.payment.payjp.demo-test-enabled=true")
            }
    }

    @Test
    fun `the mock binding is gated on a property rather than on bean absence`() {
        // ConditionalOnMissingBean would make the mock the default for every
        // environment, which is the failure mode this guards against.
        val condition = PaymentGatewayConfig::class.java
            .getDeclaredMethod("mockPaymentGateway")
            .getAnnotation(ConditionalOnProperty::class.java)

        assertThat(condition).isNotNull
        assertThat(condition.prefix).isEqualTo("app.payment")
        assertThat(condition.name).containsExactly("provider")
        assertThat(condition.havingValue).isEqualTo("mock")
        // matchIfMissing defaults to false: an absent property must not bind the mock.
        assertThat(condition.matchIfMissing).isFalse()
    }

    @Test
    fun `production configuration does not enable the mock gateway`() {
        val production = PaymentGatewayConfigTest::class.java
            .getResourceAsStream("/application-prod.properties")
            ?.bufferedReader()
            ?.readText()
            ?: error("application-prod.properties is missing")

        assertThat(production).doesNotContain("app.payment.provider=mock")
    }
}
