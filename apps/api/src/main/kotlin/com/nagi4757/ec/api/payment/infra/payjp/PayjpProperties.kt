package com.nagi4757.ec.api.payment.infra.payjp

import org.springframework.boot.context.properties.ConfigurationProperties
import java.time.Duration

/**
 * PAY.JP settings. The keys come from the environment, never from a file in the
 * repository: on a developer machine from a file outside it, later from SSM.
 */
@ConfigurationProperties(prefix = "app.payment.payjp")
data class PayjpProperties(
    val secretKey: String = "",
    /** Not used by the server; required with the secret key so both are test keys. */
    val publicKey: String = "",
    /** Only `test` is accepted in this phase; live mode needs its own review. */
    val mode: String = TEST_MODE,
    /** The explicit switch for PAY.JP test mode on a developer machine (local profile only). */
    val localTestEnabled: Boolean = false,
    val baseUrl: String = API_BASE_URL,
    val connectTimeout: Duration = Duration.ofSeconds(3),
    val readTimeout: Duration = Duration.ofSeconds(10)
) {
    /** Never prints a key. */
    override fun toString(): String =
        "PayjpProperties(mode=$mode, localTestEnabled=$localTestEnabled, baseUrl=$baseUrl, " +
            "connectTimeout=$connectTimeout, readTimeout=$readTimeout)"

    /**
     * Refuses a configuration that could reach live mode, a key that does not belong
     * to test mode, and any environment PAY.JP is not enabled for yet (ADR-004):
     *
     * - never with the `demo` or `prod` profile;
     * - in tests (`test`, `integration-test`), with any base URL, so a stub can answer;
     * - otherwise only with the `local` profile, `local-test-enabled=true`, a test
     *   public key, and the real API address.
     *
     * The messages never contain a key.
     */
    fun checked(activeProfiles: Collection<String>): PayjpProperties {
        check(mode == TEST_MODE) {
            "app.payment.payjp.mode must be '$TEST_MODE': live mode is not enabled (ADR-004)"
        }
        check(TEST_SECRET_KEY.matches(secretKey)) {
            "app.payment.payjp.secret-key must be a PAY.JP test secret key (sk_test_...)"
        }
        check(activeProfiles.none { it in DEPLOYED_PROFILES }) {
            "app.payment.payjp: PAY.JP is not enabled for the ${DEPLOYED_PROFILES.joinToString(" or ")} profile (ADR-004)"
        }
        if (activeProfiles.any { it in TEST_PROFILES }) return this

        check(LOCAL_PROFILE in activeProfiles && localTestEnabled) {
            "app.payment.payjp: outside tests, PAY.JP test mode runs only with the '$LOCAL_PROFILE' profile " +
                "and app.payment.payjp.local-test-enabled=true"
        }
        check(TEST_PUBLIC_KEY.matches(publicKey)) {
            "app.payment.payjp.public-key must be a PAY.JP test public key (pk_test_...)"
        }
        check(baseUrl == API_BASE_URL) {
            "app.payment.payjp.base-url must be $API_BASE_URL outside tests"
        }
        return this
    }

    companion object {
        const val TEST_MODE = "test"
        const val API_BASE_URL = "https://api.pay.jp"
        private const val LOCAL_PROFILE = "local"
        private val DEPLOYED_PROFILES = listOf("demo", "prod")
        private val TEST_PROFILES = setOf("test", "integration-test")
        private val TEST_SECRET_KEY = Regex("^sk_test_[A-Za-z0-9]+$")
        private val TEST_PUBLIC_KEY = Regex("^pk_test_[A-Za-z0-9]+$")
    }
}
