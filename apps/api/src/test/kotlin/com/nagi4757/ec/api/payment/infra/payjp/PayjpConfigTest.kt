package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.mockito.Mockito.mock
import org.springframework.boot.test.context.assertj.AssertableApplicationContext
import org.springframework.boot.test.context.runner.ApplicationContextRunner
import org.springframework.core.env.StandardEnvironment
import org.springframework.core.env.SystemEnvironmentPropertySource
import org.springframework.data.redis.core.StringRedisTemplate

/**
 * The PAY.JP client exists only when asked for, only with test keys, and outside
 * tests only on a developer machine that switched it on explicitly (ADR-004).
 */
class PayjpConfigTest {
    // The call limiter's Valkey template; never reached by these tests.
    private val runner = ApplicationContextRunner().withUserConfiguration(PayjpConfig::class.java)
        .withBean(StringRedisTemplate::class.java, { mock(StringRedisTemplate::class.java) })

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
    fun `binds the client in tests with a test secret key, whatever the base URL`() {
        listOf("test", "integration-test").forEach { profile ->
            runner.withProfiles(profile)
                .withPropertyValues(
                    "app.payment.provider=payjp",
                    "app.payment.payjp.secret-key=$TEST_KEY",
                    "app.payment.payjp.base-url=http://localhost:9"
                )
                .run { context ->
                    assertThat(context).hasSingleBean(PaymentFlowProvider::class.java)
                    assertThat(context.getBean(PaymentFlowProvider::class.java).liveMode).isFalse()
                }
        }
    }

    @Test
    fun `binds the client on a developer machine only with the local profile, the switch and both test keys`() {
        runner.withProfiles("local").withPropertyValues(*LOCAL.toTypedArray()).run { context ->
            assertThat(context).hasSingleBean(PaymentFlowProvider::class.java)
            assertThat(context.getBean(PaymentFlowProvider::class.java).liveMode).isFalse()
        }
    }

    @Test
    fun `the local settings bind from the environment variables the runbook uses`() {
        // docs/payjp-local-test-mode.md starts the API with these names.
        val environment = mapOf(
            "APP_PAYMENT_PROVIDER" to "payjp",
            "APP_PAYMENT_PAYJP_LOCALTESTENABLED" to "true",
            "APP_PAYMENT_PAYJP_SECRETKEY" to TEST_KEY,
            "APP_PAYMENT_PAYJP_PUBLICKEY" to TEST_PUBLIC_KEY
        )
        runner.withProfiles("local")
            .withInitializer {
                it.environment.propertySources.addFirst(
                    SystemEnvironmentPropertySource(StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME, environment)
                )
            }
            .run { context ->
                assertThat(context).hasSingleBean(PaymentFlowProvider::class.java)
                assertThat(context.getBean(PayjpProperties::class.java).localTestEnabled).isTrue()
            }
    }

    @Test
    fun `refuses demo and prod, even with the local profile, the switch and a test profile`() {
        listOf(
            listOf("demo"),
            listOf("prod"),
            listOf("local", "demo"),
            listOf("integration-test", "prod")
        ).forEach { profiles ->
            runner.withProfiles(*profiles.toTypedArray()).withPropertyValues(*LOCAL.toTypedArray()).run { context ->
                assertRefused(context, "not enabled for the demo or prod profile")
            }
        }
    }

    @Test
    fun `refuses a developer machine without every local condition`() {
        val refused = mapOf(
            "no profile" to (emptyList<String>() to LOCAL),
            "another profile" to (listOf("staging") to LOCAL),
            "switch off" to (listOf("local") to LOCAL - SWITCH),
            "switch false" to (listOf("local") to LOCAL - SWITCH + "app.payment.payjp.local-test-enabled=false"),
            "no public key" to (listOf("local") to LOCAL - PUBLIC),
            "live public key" to (listOf("local") to LOCAL - PUBLIC + "app.payment.payjp.public-key=$LIVE_PUBLIC_KEY"),
            "a stub address" to (listOf("local") to LOCAL + "app.payment.payjp.base-url=http://localhost:9"),
            "another address" to (listOf("local") to LOCAL + "app.payment.payjp.base-url=https://api.pay.jp.example")
        )
        refused.forEach { (case, setup) ->
            val (profiles, properties) = setup
            runner.withProfiles(*profiles.toTypedArray()).withPropertyValues(*properties.toTypedArray()).run { context ->
                assertThat(context).describedAs(case).hasFailed()
                assertRefused(context, "app.payment.payjp")
            }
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
            runner.withProfiles("integration-test")
                .withPropertyValues("app.payment.provider=payjp", *properties.toTypedArray())
                .run { context -> assertRefused(context, "app.payment.payjp") }
        }
    }

    @Test
    fun `the properties never print a key or the webhook token`() {
        val printed = PayjpProperties(secretKey = TEST_KEY, publicKey = TEST_PUBLIC_KEY, webhookToken = WEBHOOK_TOKEN).toString()
        assertThat(printed).doesNotContain(TEST_KEY).doesNotContain(TEST_PUBLIC_KEY).doesNotContain(WEBHOOK_TOKEN)
        assertThat(printed).contains("webhookToken=set")
    }

    @Test
    fun `a webhook token that is an API key, short or spaced is refused, without printing it`() {
        listOf(TEST_KEY, TEST_PUBLIC_KEY, "whtok_short", "whtok_with space_0001").forEach { token ->
            runner.withProfiles("integration-test")
                .withPropertyValues("app.payment.provider=payjp", "app.payment.payjp.secret-key=$TEST_KEY", "app.payment.payjp.webhook-token=$token")
                .run { context ->
                    assertRefused(context, "app.payment.payjp.webhook-token")
                    assertThat(generateSequence(context.startupFailure) { it.cause }.joinToString { it.message.orEmpty() })
                        .doesNotContain(token)
                }
        }
        // No token at all is allowed: webhooks are then refused, and reconciliation alone recovers.
        runner.withProfiles("integration-test")
            .withPropertyValues("app.payment.provider=payjp", "app.payment.payjp.secret-key=$TEST_KEY")
            .run { context -> assertThat(context).hasNotFailed() }
    }

    @Test
    fun `limits and job settings out of their bounds are refused`() {
        listOf(
            "app.payment.payjp.limits.customer-per-minute=0",
            "app.payment.payjp.limits.provider-lookups-per-minute=100000",
            "app.payment.payjp.jobs.inbox-batch-size=0",
            "app.payment.payjp.jobs.reconcile-batch-size=51",
            "app.payment.payjp.jobs.reconcile-max-checks=0",
            "app.payment.payjp.jobs.inbox-interval=0s",
            "app.payment.payjp.jobs.reconcile-retry-max=1s",
            // Shorter than six calls at the HTTP timeouts: a live worker could be overtaken.
            "app.payment.payjp.jobs.claim-lease=30s",
            "app.payment.payjp.jobs.reconcile-retry-base=2m"
        ).forEach { setting ->
            runner.withProfiles("integration-test")
                .withPropertyValues("app.payment.provider=payjp", "app.payment.payjp.secret-key=$TEST_KEY", setting)
                .run { context -> assertRefused(context, "app.payment.payjp.") }
        }
    }

    private fun assertRefused(context: AssertableApplicationContext, expected: String) {
        assertThat(context).hasFailed()
        val message = generateSequence(context.startupFailure) { it.cause }.joinToString(" | ") { it.message.orEmpty() }
        assertThat(message).contains(expected)
        listOf(TEST_KEY, LIVE_KEY, TEST_PUBLIC_KEY, LIVE_PUBLIC_KEY).forEach { assertThat(message).doesNotContain(it) }
    }

    private fun ApplicationContextRunner.withProfiles(vararg profiles: String): ApplicationContextRunner =
        withInitializer { it.environment.setActiveProfiles(*profiles) }

    private companion object {
        // Shaped like keys, valid for nothing. Split so that no secret scanner
        // mistakes the source for a leaked key.
        const val TEST_KEY = "sk_" + "test_configtestdummy"
        const val LIVE_KEY = "sk_" + "live_configtestdummy"
        const val TEST_PUBLIC_KEY = "pk_" + "test_configtestdummy"
        const val LIVE_PUBLIC_KEY = "pk_" + "live_configtestdummy"
        const val WEBHOOK_TOKEN = "whtok_" + "configtestdummy0001"
        const val SWITCH = "app.payment.payjp.local-test-enabled=true"
        const val PUBLIC = "app.payment.payjp.public-key=$TEST_PUBLIC_KEY"
        val LOCAL = listOf("app.payment.provider=payjp", "app.payment.payjp.secret-key=$TEST_KEY", SWITCH, PUBLIC)
    }
}
