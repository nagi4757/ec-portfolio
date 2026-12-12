package com.nagi4757.ec.api.payment.infra.payjp

import org.springframework.boot.context.properties.ConfigurationProperties
import java.time.Duration

/**
 * PAY.JP settings. The secret key comes from the environment (an SSM SecureString
 * referenced by the task definition), never from a file in the repository.
 */
@ConfigurationProperties(prefix = "app.payment.payjp")
data class PayjpProperties(
    val secretKey: String = "",
    /** Only `test` is accepted in this phase; live mode needs its own review. */
    val mode: String = TEST_MODE,
    val baseUrl: String = "https://api.pay.jp",
    val connectTimeout: Duration = Duration.ofSeconds(3),
    val readTimeout: Duration = Duration.ofSeconds(10)
) {
    /** Never prints the key. */
    override fun toString(): String =
        "PayjpProperties(mode=$mode, baseUrl=$baseUrl, connectTimeout=$connectTimeout, readTimeout=$readTimeout)"

    /**
     * Refuses a configuration that could reach live mode, or a key that does not
     * belong to the configured mode. The messages never contain the key.
     */
    fun checked(): PayjpProperties {
        check(mode == TEST_MODE) {
            "app.payment.payjp.mode must be '$TEST_MODE': live mode is not enabled (ADR-004)"
        }
        check(TEST_SECRET_KEY.matches(secretKey)) {
            "app.payment.payjp.secret-key must be a PAY.JP test secret key (sk_test_...)"
        }
        return this
    }

    companion object {
        const val TEST_MODE = "test"
        private val TEST_SECRET_KEY = Regex("^sk_test_[A-Za-z0-9]+$")
    }
}
