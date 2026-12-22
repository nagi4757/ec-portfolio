package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import com.nagi4757.ec.api.payment.application.ProviderCallLimiter
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.boot.context.properties.EnableConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.core.env.Environment
import org.springframework.data.redis.core.StringRedisTemplate
import org.springframework.http.client.SimpleClientHttpRequestFactory
import org.springframework.web.client.RestClient

/**
 * Binds the PAY.JP payment-flow client only when `app.payment.provider=payjp`. Every
 * profile in this repository sets `mock`, so nothing here is active unless asked for.
 *
 * PAY.JP runs in test mode only, where that is safe ([PayjpProperties.checked]): in
 * tests, on a developer machine with the `local` profile and an explicit switch, and on
 * the Demo with the `demo` profile and its own explicit switch, which Terraform sets only
 * at `payjp_demo_stage=on`. The `prod` profile refuses to start with it. No
 * PaymentGateway is bound for this provider; the PaymentGatewayPresenceCheck requires
 * this client instead.
 *
 * Every lookup the client sends counts against one budget shared by all API tasks
 * ([LookupBudgetedPaymentFlowProvider]).
 */
@Configuration
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
@EnableConfigurationProperties(PayjpProperties::class)
class PayjpConfig {
    @Bean
    fun providerCallLimiter(redis: StringRedisTemplate, properties: PayjpProperties): ProviderCallLimiter =
        RedisProviderCallLimiter(redis, properties.limits)

    @Bean
    fun payjpPaymentFlowProvider(
        properties: PayjpProperties,
        environment: Environment,
        limiter: ProviderCallLimiter
    ): PaymentFlowProvider {
        val checked = properties.checked(environment.activeProfiles.toList())
        val requestFactory = SimpleClientHttpRequestFactory().apply {
            setConnectTimeout(checked.connectTimeout)
            setReadTimeout(checked.readTimeout)
        }
        val client = RestClient.builder()
            .baseUrl(checked.baseUrl)
            .requestFactory(requestFactory)
            .defaultHeaders { it.setBasicAuth(checked.secretKey, "") }
            .build()
        return LookupBudgetedPaymentFlowProvider(
            PayjpPaymentFlowProvider(client, liveMode = false, onRateLimited = limiter::pause),
            limiter
        )
    }
}
