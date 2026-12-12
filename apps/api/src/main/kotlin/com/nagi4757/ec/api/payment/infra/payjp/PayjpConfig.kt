package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.PaymentFlowProvider
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty
import org.springframework.boot.context.properties.EnableConfigurationProperties
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.http.client.SimpleClientHttpRequestFactory
import org.springframework.web.client.RestClient

/**
 * Binds the PAY.JP payment-flow client only when `app.payment.provider=payjp`. Every
 * profile in this repository sets `mock`, so nothing here is active unless asked for.
 *
 * Payments and full refunds through PAY.JP exist on the server, but the browser
 * checkout (payments.js) and webhooks do not yet (ADR-004). Until they do, no
 * PaymentGateway exists for this provider and the application refuses to start with
 * it, through the existing PaymentGatewayPresenceCheck; only tests supply one.
 */
@Configuration
@ConditionalOnProperty(prefix = "app.payment", name = ["provider"], havingValue = "payjp")
@EnableConfigurationProperties(PayjpProperties::class)
class PayjpConfig {
    @Bean
    fun payjpPaymentFlowProvider(properties: PayjpProperties): PaymentFlowProvider {
        val checked = properties.checked()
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
