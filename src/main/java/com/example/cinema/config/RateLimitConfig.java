package com.example.cinema.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.MeterRegistry;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;

/**
 * Registers the E3 concurrency limit. Set {@code cinema.rate-limit.enabled=false} to measure the same
 * build without a limit.
 */
@Configuration
@ConditionalOnProperty(name = "cinema.rate-limit.enabled", havingValue = "true", matchIfMissing = true)
public class RateLimitConfig {

    /**
     * Runs after {@code RequestIdFilter} (highest precedence), so a 429 carries the request ID, and before
     * Spring Security (order -100), so a rejected request costs no JWT validation.
     */
    static final int FILTER_ORDER = Ordered.HIGHEST_PRECEDENCE + 10;

    @Bean
    FilterRegistrationBean<ConcurrencyLimitFilter> concurrencyLimitFilter(
            @Value("${cinema.rate-limit.max-concurrent-requests}") int maxConcurrentRequests,
            @Value("${cinema.rate-limit.max-wait}") Duration maxWait,
            @Value("${cinema.rate-limit.retry-after}") Duration retryAfter,
            ObjectMapper objectMapper,
            MeterRegistry meterRegistry
    ) {
        var registration = new FilterRegistrationBean<>(new ConcurrencyLimitFilter(
                maxConcurrentRequests, maxWait, retryAfter, objectMapper, meterRegistry));
        registration.setOrder(FILTER_ORDER);
        return registration;
    }
}
