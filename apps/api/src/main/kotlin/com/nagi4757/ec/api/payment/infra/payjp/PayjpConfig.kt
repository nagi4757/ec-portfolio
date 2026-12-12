package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.boot.context.properties.EnableConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.core.env.Environment
import org.springframework.http.client.SimpleClientHttpRequestFactory
import org.springframework.web.client.RestClient

/**
 * Binds the PAY.JP payment-flow client only when `app.payment.provider=payjp`. Every
 * profile in this repository sets `mock`, so nothing here is active unless asked for.
 *
 * Webhooks are not built yet (ADR-004), so PAY.JP is enabled only where that is
 * safe: in tests, and in test mode on a developer machine with the `local` profile
 * and an explicit switch ([PayjpProperties.checked]). The `demo` and `prod` profiles
 * refuse to start with it. No PaymentGateway is bound for this provider; the
 * PaymentGatewayPresenceCheck requires this client instead.
 */
@Configuration
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
@EnableConfigurationProperties(PayjpProperties::class)
class PayjpConfig {
    @Bean
    fun payjpPaymentFlowProvider(properties: PayjpProperties, environment: Environment): PaymentFlowProvider {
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
        return PayjpPaymentFlowProvider(client, liveMode = false)
    }
}
