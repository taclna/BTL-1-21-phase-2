package com.example.cinema.config;

import com.example.cinema.shared.api.ErrorResponse;
import com.example.cinema.shared.api.RequestIdFilter;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.time.Duration;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * Phase 2, experiment E3 (ADR-004): limits how many requests the application processes at the same time.
 *
 * <p>A request that finds every permit taken waits up to {@code maxWait}; if none is freed it is rejected
 * at once with {@code 429 TOO_MANY_REQUESTS} instead of queueing in Tomcat and Hikari and slowing every
 * other request down. Actuator endpoints are exempt so health checks keep working under overload.
 * The limit is per instance: two instances allow twice as many requests in total.
 */
final class ConcurrencyLimitFilter extends OncePerRequestFilter {

    static final String ERROR_CODE = "TOO_MANY_REQUESTS";
    static final String REJECTED_METRIC = "cinema.rate_limit.rejected";
    static final String IN_FLIGHT_METRIC = "cinema.rate_limit.in_flight";

    private final int maxConcurrentRequests;
    private final Semaphore permits;
    private final long maxWaitNanos;
    private final String retryAfterSeconds;
    private final ObjectMapper objectMapper;
    private final Counter rejected;

    ConcurrencyLimitFilter(
            int maxConcurrentRequests,
            Duration maxWait,
            Duration retryAfter,
            ObjectMapper objectMapper,
            MeterRegistry meterRegistry
    ) {
        if (maxConcurrentRequests < 1) {
            throw new IllegalArgumentException("max-concurrent-requests must be at least 1");
        }
        if (maxWait == null || maxWait.isNegative()) {
            throw new IllegalArgumentException("max-wait must not be negative");
        }
        if (retryAfter == null || retryAfter.toSeconds() < 1) {
            throw new IllegalArgumentException("retry-after must be at least 1 second");
        }
        this.maxConcurrentRequests = maxConcurrentRequests;
        // Fair, so requests that are already waiting get the next free permit in arrival order.
        this.permits = new Semaphore(maxConcurrentRequests, true);
        this.maxWaitNanos = maxWait.toNanos();
        this.retryAfterSeconds = Long.toString(retryAfter.toSeconds());
        this.objectMapper = objectMapper;
        this.rejected = Counter.builder(REJECTED_METRIC)
                .description("Requests rejected with 429 because the concurrency limit was reached")
                .register(meterRegistry);
        Gauge.builder(IN_FLIGHT_METRIC, permits, available -> maxConcurrentRequests - available.availablePermits())
                .description("Requests currently holding a concurrency permit")
                .register(meterRegistry);
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String path = request.getRequestURI().substring(request.getContextPath().length());
        return path.equals("/actuator") || path.startsWith("/actuator/");
    }

    @Override
    protected void doFilterInternal(
            HttpServletRequest request,
            HttpServletResponse response,
            FilterChain chain
    ) throws ServletException, IOException {
        if (!acquirePermit()) {
            rejected.increment();
            reject(request, response);
            return;
        }
        try {
            chain.doFilter(request, response);
        } finally {
            permits.release();
        }
    }

    int maxConcurrentRequests() {
        return maxConcurrentRequests;
    }

    private boolean acquirePermit() {
        try {
            return permits.tryAcquire(maxWaitNanos, TimeUnit.NANOSECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return false;
        }
    }

    private void reject(HttpServletRequest request, HttpServletResponse response) throws IOException {
        response.setStatus(HttpStatus.TOO_MANY_REQUESTS.value());
        response.setHeader(HttpHeaders.RETRY_AFTER, retryAfterSeconds);
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        objectMapper.writeValue(response.getOutputStream(), ErrorResponse.of(
                ERROR_CODE, "Server is busy, please retry later", RequestIdFilter.get(request)));
    }
}
