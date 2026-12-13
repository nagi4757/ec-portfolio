package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.integration.ScriptedPaymentFlowProvider
import com.nagi4757.ec.api.payment.application.CreatePaymentFlowRequest
import com.nagi4757.ec.api.payment.application.CreateProviderRefundRequest
import com.nagi4757.ec.api.payment.application.PaymentFlowCreateResult
import com.nagi4757.ec.api.payment.application.PaymentFlowLookupResult
import com.nagi4757.ec.api.payment.application.PaymentFlowPageResult
import com.nagi4757.ec.api.payment.application.ProviderCallLimit
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import com.nagi4757.ec.api.payment.application.ProviderEventLookupResult
import com.nagi4757.ec.api.payment.application.ProviderRefundCreateResult
import com.nagi4757.ec.api.payment.application.ProviderRefundListResult
import com.nagi4757.ec.api.payment.application.ProviderRefundLookupResult
import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.springframework.data.redis.connection.RedisStandaloneConfiguration
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory
import org.springframework.data.redis.core.StringRedisTemplate
import java.net.ServerSocket
import java.time.Duration

/** The shared lookup budget (ADR-004 B7) and the limiter's behaviour when Valkey fails. */
class LookupBudgetedPaymentFlowProviderTest {
    private val delegate = ScriptedPaymentFlowProvider()
    private val limiter = SwitchLimiter()
    private val provider = LookupBudgetedPaymentFlowProvider(delegate, limiter)

    @Test
    fun `a refused lookup is unavailable and never reaches PAY JP`() {
        limiter.allow = false

        assertThat(provider.get("pfw_any")).isEqualTo(PaymentFlowLookupResult.Unavailable)
        assertThat(provider.listFlows(null)).isEqualTo(PaymentFlowPageResult.Unavailable)
        assertThat(provider.getRefund("pyr_any")).isEqualTo(ProviderRefundLookupResult.Unavailable)
        assertThat(provider.listRefunds("pfw_any")).isEqualTo(ProviderRefundListResult.Unavailable)
        assertThat(provider.getEvent("evnt_any")).isEqualTo(ProviderEventLookupResult.Unavailable)

        assertThat(delegate.gets + delegate.refundGets + delegate.refundListings + delegate.eventGets).isEmpty()
        assertThat(delegate.flowListings.get()).isZero()
        assertThat(limiter.asked).containsOnly(ProviderCallLimit.PROVIDER_LOOKUP to "all")
    }

    @Test
    fun `a request that changes money is never gated, because it follows its own send claim`() {
        limiter.allow = false

        val created = provider.create(CreatePaymentFlowRequest(amountJpy = 1_000, idempotencyKey = "ec-pa-1-k", orderId = 1, paymentAttemptId = 1))
        val flowId = (created as PaymentFlowCreateResult.Created).flow.id
        provider.cancel(flowId, "ec-pc-1-k")
        val refund = provider.createRefund(
            CreateProviderRefundRequest(
                paymentFlowId = flowId,
                amountJpy = 1_000,
                idempotencyKey = "ec-pr-1-k",
                orderId = 1,
                paymentAttemptId = 1,
                refundAttemptId = 1
            )
        )

        assertThat(delegate.creates).hasSize(1)
        assertThat(delegate.cancels).containsExactly(flowId)
        assertThat(refund).isInstanceOf(ProviderRefundCreateResult.Created::class.java)
        assertThat(delegate.refundCreates).hasSize(1)
        assertThat(limiter.asked).isEmpty()
        assertThat(provider.liveMode).isFalse()
    }

    @Test
    fun `an unreachable Valkey refuses every call instead of allowing them all`() {
        val closedPort = ServerSocket(0).use { it.localPort }
        val factory = LettuceConnectionFactory(RedisStandaloneConfiguration("127.0.0.1", closedPort)).apply {
            afterPropertiesSet()
            start()
        }
        try {
            val valkeyDown = RedisProviderCallLimiter(StringRedisTemplate(factory), PayjpProperties.Limits())

            ProviderCallLimit.entries.forEach { limit ->
                assertThat(valkeyDown.tryAcquire(limit, "subject")).describedAs(limit.name).isFalse()
            }
            // Storing a pause fails quietly: the calls are refused anyway.
            valkeyDown.pause(Duration.ofSeconds(30))
        } finally {
            factory.destroy()
        }
    }

    private class SwitchLimiter : ProviderCallLimiter {
        var allow = true
        val asked = mutableListOf<Pair<ProviderCallLimit, String>>()

        override fun tryAcquire(limit: ProviderCallLimit, subject: String): Boolean {
            asked += limit to subject
            return allow
        }

        override fun pause(duration: Duration) = Unit
    }
}
