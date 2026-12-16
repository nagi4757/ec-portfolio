package com.nagi4757.ec.api.common.security

import org.assertj.core.api.Assertions.assertThat
import org.junit.jupiter.api.Test
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.ValueSource
import org.springframework.boot.test.context.runner.ApplicationContextRunner

/** The switch that turns legacy ADMIN off, and the settings it refuses (ADR-002). */
class LegacyAdminAccessTest {
    private val runner = ApplicationContextRunner().withBean(LegacyAdminAccess::class.java)

    @Test
    fun `unset, legacy ADMIN stays on and both roles are allowed`() {
        runner.run { context ->
            val access = context.getBean(LegacyAdminAccess::class.java)
            assertThat(access.enabled).isTrue()
            assertThat(access.allows("ADMIN")).isTrue()
            assertThat(access.allows("USER")).isTrue()
        }
    }

    @Test
    fun `off with Cognito on, only USER is allowed`() {
        runner.withPropertyValues("app.auth.legacy.admin-enabled=false", "app.auth.cognito.enabled=true").run { context ->
            val access = context.getBean(LegacyAdminAccess::class.java)
            assertThat(access.allows("ADMIN")).isFalse()
            assertThat(access.allows("USER")).isTrue()
        }
    }

    @Test
    fun `off with Cognito off, the start-up fails because no administrator could sign in`() {
        listOf(arrayOf("app.auth.legacy.admin-enabled=false"), arrayOf("app.auth.legacy.admin-enabled=false", "app.auth.cognito.enabled=false"))
            .forEach { properties ->
                runner.withPropertyValues(*properties).run { context ->
                    assertThat(context).hasFailed()
                    assertThat(context.startupFailure).rootCause().hasMessageContaining("needs app.auth.cognito.enabled=true")
                }
            }
    }

    @ParameterizedTest
    @ValueSource(strings = ["flase", "disabled", "", " "])
    fun `a value Spring cannot read as a boolean fails the start-up`(value: String) {
        runner.withPropertyValues("app.auth.legacy.admin-enabled=$value", "app.auth.cognito.enabled=true").run { context ->
            assertThat(context).hasFailed()
        }
    }
}
