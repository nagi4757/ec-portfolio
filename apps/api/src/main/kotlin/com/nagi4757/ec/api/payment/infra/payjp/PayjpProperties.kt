package com.nagi4757.ec.api.payment.infra.payjp

import com.nagi4757.ec.api.payment.application.ProviderCallLimit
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
    /**
     * The explicit switch for PAY.JP test mode on the Demo (demo profile only). Terraform's
     * payjp_demo_stage=on sets it with the other settings, on the Spot task and the standby.
     */
    val demoTestEnabled: Boolean = false,
    val baseUrl: String = API_BASE_URL,
    val connectTimeout: Duration = Duration.ofSeconds(3),
    val readTimeout: Duration = Duration.ofSeconds(10),
    /**
     * The token PAY.JP sends in `X-Payjp-Webhook-Token` (a static token, no signature).
     * Blank: every webhook is refused, and recovery runs on reconciliation alone.
     */
    val webhookToken: String = "",
    /**
     * Off drains PAY.JP: a checkout with a new key is refused before anything is
     * reserved, while orders already open keep every other path (payment-status,
     * resume, cancel, refunds, the webhook, the jobs, the admin reconciles). Recovery
     * is switched on its own, by [Jobs.enabled] and the webhook token.
     */
    val newCheckoutsEnabled: Boolean = true,
    val limits: Limits = Limits(),
    val jobs: Jobs = Jobs()
) {
    /** Never prints a key or the webhook token. */
    override fun toString(): String =
        "PayjpProperties(mode=$mode, localTestEnabled=$localTestEnabled, demoTestEnabled=$demoTestEnabled, baseUrl=$baseUrl, " +
            "connectTimeout=$connectTimeout, readTimeout=$readTimeout, " +
            "webhookToken=${if (webhookToken.isBlank()) "unset" else "set"}, newCheckoutsEnabled=$newCheckoutsEnabled, " +
            "limits=$limits, jobs=$jobs)"

    /**
     * Calls per minute ([ProviderCallLimit]). Each counts in one-minute windows, except
     * the shared lookup budget: it counts a sixth of its value per ten seconds, so that
     * a window boundary lets through at most a third of a minute's budget at once.
     */
    data class Limits(
        val customerPerMinute: Int = 20,
        val operatorOrderPerMinute: Int = 6,
        val flowScanPerMinute: Int = 1,
        val automaticPerMinute: Int = 15,
        val providerLookupsPerMinute: Int = 120
    ) {
        fun perMinute(limit: ProviderCallLimit): Int = when (limit) {
            ProviderCallLimit.CUSTOMER -> customerPerMinute
            ProviderCallLimit.OPERATOR_ORDER -> operatorOrderPerMinute
            ProviderCallLimit.FLOW_SCAN -> flowScanPerMinute
            ProviderCallLimit.AUTOMATIC -> automaticPerMinute
            ProviderCallLimit.PROVIDER_LOOKUP -> providerLookupsPerMinute
        }
    }

    /**
     * The webhook inbox worker and the reconciliation pass. Each task runs them on
     * the single scheduler thread, so they never overlap within a task; across tasks
     * every item is claimed in the database first.
     */
    data class Jobs(
        val enabled: Boolean = true,
        val initialDelay: Duration = Duration.ofSeconds(60),
        val inboxInterval: Duration = Duration.ofSeconds(30),
        val inboxBatchSize: Int = 5,
        val inboxMaxAttempts: Int = 8,
        val inboxRetryBase: Duration = Duration.ofSeconds(30),
        val inboxRetryMax: Duration = Duration.ofHours(1),
        val reconcileInterval: Duration = Duration.ofSeconds(60),
        val reconcileBatchSize: Int = 5,
        /** An attempt younger than this may still be in the customer's hands. */
        val reconcileMinAge: Duration = Duration.ofMinutes(2),
        val reconcileMaxChecks: Int = 12,
        /** At least [claimLease]: a reconciliation claim holds its attempt until the next check. */
        val reconcileRetryBase: Duration = Duration.ofMinutes(3),
        val reconcileRetryMax: Duration = Duration.ofHours(6),
        /**
         * How long a claimed inbox event is held for its worker. Longer than one item can
         * take (checked against the HTTP timeouts), so a live worker is never overtaken;
         * a worker that died leaves the event to the next one once it ends.
         */
        val claimLease: Duration = Duration.ofMinutes(3)
    )

    /**
     * Refuses a configuration that could reach live mode, a key that does not belong
     * to test mode, and any environment PAY.JP is not enabled for yet (ADR-004):
     *
     * - never with the `prod` profile;
     * - with the `demo` profile only with `demo-test-enabled=true`, no local or test
     *   profile beside it, a test public key, and the real API address;
     * - in tests (`test`, `integration-test`), with any base URL, so a stub can answer;
     * - otherwise only with the `local` profile, `local-test-enabled=true`, a test
     *   public key, and the real API address.
     *
     * The messages never contain a key.
     */
    fun checked(activeProfiles: Collection<String>): PayjpProperties {
        checkOperations()
        check(mode == TEST_MODE) {
            "app.payment.payjp.mode must be '$TEST_MODE': live mode is not enabled (ADR-004)"
        }
        check(TEST_SECRET_KEY.matches(secretKey)) {
            "app.payment.payjp.secret-key must be a PAY.JP test secret key (sk_test_...)"
        }
        check(PROD_PROFILE !in activeProfiles) {
            "app.payment.payjp: PAY.JP is not enabled for the $PROD_PROFILE profile (ADR-004)"
        }
        if (DEMO_PROFILE in activeProfiles) {
            check(demoTestEnabled && activeProfiles.none { it == LOCAL_PROFILE || it in TEST_PROFILES }) {
                "app.payment.payjp: PAY.JP is not enabled for the $DEMO_PROFILE profile without " +
                    "app.payment.payjp.demo-test-enabled=true and no local or test profile (ADR-004)"
            }
            return checkedRealTestApi()
        }
        if (activeProfiles.any { it in TEST_PROFILES }) return this

        check(LOCAL_PROFILE in activeProfiles && localTestEnabled) {
            "app.payment.payjp: outside tests, PAY.JP test mode runs only with the '$LOCAL_PROFILE' profile " +
                "and app.payment.payjp.local-test-enabled=true"
        }
        return checkedRealTestApi()
    }

    /** A developer machine and the Demo call the real test-mode API with both test keys. */
    private fun checkedRealTestApi(): PayjpProperties {
        check(TEST_PUBLIC_KEY.matches(publicKey)) {
            "app.payment.payjp.public-key must be a PAY.JP test public key (pk_test_...)"
        }
        check(baseUrl == API_BASE_URL) {
            "app.payment.payjp.base-url must be $API_BASE_URL outside tests"
        }
        return this
    }

    /**
     * The webhook token must not be an API key put in the wrong place, and must be
     * long enough not to be guessed. Limits and job settings must be positive and
     * bounded. The messages never contain the token.
     */
    private fun checkOperations() {
        if (webhookToken.isNotBlank()) {
            check(!webhookToken.startsWith("sk_") && !webhookToken.startsWith("pk_")) {
                "app.payment.payjp.webhook-token must be the webhook token, not an API key"
            }
            check(webhookToken.length >= MIN_WEBHOOK_TOKEN_LENGTH && webhookToken.none { it.isWhitespace() }) {
                "app.payment.payjp.webhook-token is not a usable token"
            }
        }
        ProviderCallLimit.entries.forEach { limit ->
            check(limits.perMinute(limit) in 1..MAX_PER_MINUTE) {
                "app.payment.payjp.limits: every limit must be between 1 and $MAX_PER_MINUTE per minute"
            }
        }
        with(jobs) {
            check(listOf(inboxBatchSize, reconcileBatchSize).all { it in 1..MAX_BATCH }) {
                "app.payment.payjp.jobs: batch sizes must be between 1 and $MAX_BATCH"
            }
            check(listOf(inboxMaxAttempts, reconcileMaxChecks).all { it in 1..MAX_TRIES }) {
                "app.payment.payjp.jobs: attempt limits must be between 1 and $MAX_TRIES"
            }
            val durations = listOf(
                initialDelay, inboxInterval, inboxRetryBase, inboxRetryMax,
                reconcileInterval, reconcileMinAge, reconcileRetryBase, reconcileRetryMax
            )
            check(durations.all { it >= Duration.ofSeconds(1) }) {
                "app.payment.payjp.jobs: every interval must be at least one second"
            }
            check(inboxRetryMax >= inboxRetryBase && reconcileRetryMax >= reconcileRetryBase) {
                "app.payment.payjp.jobs: a retry maximum must not be below its base"
            }
            check(claimLease >= connectTimeout.plus(readTimeout).multipliedBy(MAX_CALLS_PER_ITEM.toLong())) {
                "app.payment.payjp.jobs.claim-lease must cover $MAX_CALLS_PER_ITEM provider calls at the HTTP timeouts"
            }
            check(reconcileRetryBase >= claimLease) {
                "app.payment.payjp.jobs.reconcile-retry-base must not be below the claim lease"
            }
        }
    }

    companion object {
        const val TEST_MODE = "test"
        const val API_BASE_URL = "https://api.pay.jp"
        private const val LOCAL_PROFILE = "local"
        private const val DEMO_PROFILE = "demo"
        private const val PROD_PROFILE = "prod"
        private val TEST_PROFILES = setOf("test", "integration-test")
        private val TEST_SECRET_KEY = Regex("^sk_test_[A-Za-z0-9]+$")
        private val TEST_PUBLIC_KEY = Regex("^pk_test_[A-Za-z0-9]+$")
        private const val MIN_WEBHOOK_TOKEN_LENGTH = 16
        private const val MAX_PER_MINUTE = 6_000
        private const val MAX_BATCH = 50
        private const val MAX_TRIES = 50

        /**
         * The most provider calls one job item makes: an event, a flow, three pages of
         * the flow list, and one more lookup of the decided resource.
         */
        const val MAX_CALLS_PER_ITEM = 6
    }
}
