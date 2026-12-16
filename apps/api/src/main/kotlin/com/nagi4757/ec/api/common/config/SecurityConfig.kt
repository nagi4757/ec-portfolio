package com.nagi4757.ec.api.common.config

import com.nagi4757.ec.api.common.security.JwtAuthenticationFilter
import com.nagi4757.ec.api.common.security.RestAccessDeniedHandler
import com.nagi4757.ec.api.common.security.RestAuthenticationEntryPoint
import com.nagi4757.ec.api.common.security.cognito.CognitoAccountAccess
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.beans.factory.annotation.Value
import org.springframework.http.HttpMethod
import org.springframework.security.config.annotation.web.builders.HttpSecurity
import org.springframework.security.config.http.SessionCreationPolicy
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder
import org.springframework.security.crypto.password.PasswordEncoder
import org.springframework.security.web.SecurityFilterChain
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter
import org.springframework.web.cors.CorsConfigurationSource

@Configuration
class SecurityConfig(
    private val jwtAuthenticationFilter: JwtAuthenticationFilter,
    private val restAuthenticationEntryPoint: RestAuthenticationEntryPoint,
    private val restAccessDeniedHandler: RestAccessDeniedHandler,
    private val corsConfigurationSource: CorsConfigurationSource,
    @Value("\${app.openapi.enabled:false}") private val openApiEnabled: Boolean
) {
    @Bean
    fun passwordEncoder(): PasswordEncoder = BCryptPasswordEncoder()

    @Bean
    fun securityFilterChain(http: HttpSecurity): SecurityFilterChain {
        http
            .csrf { it.disable() }
            .httpBasic { it.disable() }
            .formLogin { it.disable() }
            .cors { it.configurationSource(corsConfigurationSource) }
            .sessionManagement { it.sessionCreationPolicy(SessionCreationPolicy.STATELESS) }
            .exceptionHandling {
                it.authenticationEntryPoint(restAuthenticationEntryPoint)
                it.accessDeniedHandler(restAccessDeniedHandler)
            }
            .authorizeHttpRequests {
                if (openApiEnabled) {
                    it.requestMatchers(
                        "/v3/api-docs",
                        "/v3/api-docs.yaml",
                        "/v3/api-docs/swagger-config",
                        "/swagger-ui.html",
                        "/swagger-ui/**"
                    ).permitAll()
                }
                it
                    .requestMatchers(HttpMethod.OPTIONS, "/**").permitAll()
                    .requestMatchers(
                        "/actuator/health",
                        "/actuator/health/liveness",
                        "/actuator/health/readiness"
                    ).permitAll()
                    .requestMatchers("/api/public/**", "/error").permitAll()
                    // Called by PAY.JP with its webhook token, never with a JWT. The
                    // controller exists only with app.payment.provider=payjp and
                    // refuses any delivery without the configured token.
                    .requestMatchers(HttpMethod.POST, "/api/webhooks/payjp").permitAll()
                    .requestMatchers(HttpMethod.POST, CognitoAccountAccess.REGISTRATION_PATH)
                    .access(CognitoAccountAccess.registration())
                    .requestMatchers(HttpMethod.POST, CognitoAccountAccess.EMAIL_SYNC_PATH)
                    .access(CognitoAccountAccess.emailSync())
                    .requestMatchers("/api/admin/**").hasRole("ADMIN")
                    .requestMatchers("/api/user/**").hasAnyRole("USER", "ADMIN")
                    .anyRequest().denyAll()
            }
            .addFilterBefore(jwtAuthenticationFilter, UsernamePasswordAuthenticationFilter::class.java)

        return http.build()
    }
}
