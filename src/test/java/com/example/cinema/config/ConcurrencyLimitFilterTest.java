package com.example.cinema.config;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.example.cinema.shared.api.RequestIdFilter;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;
import jakarta.servlet.FilterChain;
import java.time.Duration;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;

class ConcurrencyLimitFilterTest {

    private final ObjectMapper objectMapper = new ObjectMapper();
    private final SimpleMeterRegistry meters = new SimpleMeterRegistry();
    private final ExecutorService executor = Executors.newCachedThreadPool();

    @AfterEach
    void stopThreads() {
        executor.shutdownNow();
    }

    @Test
    void rejectsWhenEveryPermitIsTakenWithEnvelopeRetryAfterAndRequestId() throws Exception {
        var filter = filter(1, Duration.ZERO);
        try (var held = hold(filter, "/api/v1/bookings")) {
            MockHttpServletResponse response = sendThroughRequestId(filter, "/api/v1/movies");

            assertThat(response.getStatus()).isEqualTo(429);
            assertThat(response.getHeader("Retry-After")).isEqualTo("1");
            assertThat(response.getContentType()).startsWith("application/json");
            JsonNode error = objectMapper.readTree(response.getContentAsByteArray()).path("error");
            assertThat(error.path("code").asText()).isEqualTo("TOO_MANY_REQUESTS");
            assertThat(error.path("requestId").asText()).isEqualTo(response.getHeader(RequestIdFilter.HEADER));
            assertThat(held.isStillRunning()).isTrue();
        }
    }

    @Test
    void acceptsAgainOnceAPermitIsReleased() throws Exception {
        var filter = filter(1, Duration.ZERO);
        try (var held = hold(filter, "/api/v1/bookings")) {
            assertThat(send(filter, "/api/v1/movies").getStatus()).isEqualTo(429);
            held.finish();
        }
        assertThat(send(filter, "/api/v1/movies").getStatus()).isEqualTo(200);
    }

    @Test
    void waitingRequestProceedsWhenAPermitIsFreedWithinMaxWait() throws Exception {
        var filter = filter(1, Duration.ofSeconds(5));
        try (var held = hold(filter, "/api/v1/bookings")) {
            Future<MockHttpServletResponse> waiting = executor.submit(() -> send(filter, "/api/v1/movies"));
            Thread.sleep(200);
            assertThat(waiting.isDone()).as("request should wait for a permit").isFalse();

            held.finish();

            assertThat(waiting.get(5, TimeUnit.SECONDS).getStatus()).isEqualTo(200);
        }
    }

    @Test
    void actuatorIsExemptEvenWhenFull() throws Exception {
        var filter = filter(1, Duration.ZERO);
        try (var held = hold(filter, "/api/v1/bookings")) {
            assertThat(send(filter, "/actuator/health/liveness").getStatus()).isEqualTo(200);
            assertThat(send(filter, "/actuator/prometheus").getStatus()).isEqualTo(200);
            assertThat(send(filter, "/actuatorish").getStatus()).isEqualTo(429);
        }
    }

    @Test
    void permitIsReleasedWhenTheRequestFails() throws Exception {
        var filter = filter(1, Duration.ZERO);
        FilterChain failing = (request, response) -> {
            throw new IllegalStateException("boom");
        };

        assertThatThrownBy(() -> filter.doFilter(request("/api/v1/bookings"), new MockHttpServletResponse(), failing))
                .isInstanceOf(IllegalStateException.class).hasMessage("boom");

        assertThat(send(filter, "/api/v1/movies").getStatus()).isEqualTo(200);
    }

    @Test
    void exportsRejectionsAndInFlightRequests() throws Exception {
        var filter = filter(2, Duration.ZERO);
        try (var first = hold(filter, "/a"); var second = hold(filter, "/b")) {
            assertThat(meters.get(ConcurrencyLimitFilter.IN_FLIGHT_METRIC).gauge().value()).isEqualTo(2);

            send(filter, "/c");
            send(filter, "/d");

            assertThat(meters.get(ConcurrencyLimitFilter.REJECTED_METRIC).counter().count()).isEqualTo(2);
        }
        assertThat(meters.get(ConcurrencyLimitFilter.IN_FLIGHT_METRIC).gauge().value()).isZero();
    }

    @Test
    void rejectsInvalidConfiguration() {
        assertThatThrownBy(() -> filter(0, Duration.ZERO)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> filter(1, Duration.ofMillis(-1))).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new ConcurrencyLimitFilter(1, Duration.ZERO, Duration.ofMillis(500), objectMapper, meters))
                .isInstanceOf(IllegalArgumentException.class);
    }

    private ConcurrencyLimitFilter filter(int limit, Duration maxWait) {
        return new ConcurrencyLimitFilter(limit, maxWait, Duration.ofSeconds(1), objectMapper, meters);
    }

    private static MockHttpServletRequest request(String uri) {
        var request = new MockHttpServletRequest("GET", uri);
        request.setRequestURI(uri);
        return request;
    }

    private static MockHttpServletResponse send(ConcurrencyLimitFilter filter, String uri) throws Exception {
        var response = new MockHttpServletResponse();
        filter.doFilter(request(uri), response, (req, res) -> ((MockHttpServletResponse) res).setStatus(200));
        return response;
    }

    private static MockHttpServletResponse sendThroughRequestId(ConcurrencyLimitFilter filter, String uri) throws Exception {
        var response = new MockHttpServletResponse();
        new RequestIdFilter().doFilter(request(uri), response,
                (req, res) -> filter.doFilter(req, res, (innerReq, innerRes) -> ((MockHttpServletResponse) innerRes).setStatus(200)));
        return response;
    }

    /** Starts a request on another thread and keeps it inside the filter, holding one permit. */
    private HeldRequest hold(ConcurrencyLimitFilter filter, String uri) throws Exception {
        var held = new HeldRequest();
        held.outcome = executor.submit(() -> {
            filter.doFilter(request(uri), new MockHttpServletResponse(), (req, res) -> {
                held.entered.countDown();
                try {
                    held.release.await(10, TimeUnit.SECONDS);
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                }
            });
            return null;
        });
        assertThat(held.entered.await(5, TimeUnit.SECONDS)).as("held request should get a permit").isTrue();
        return held;
    }

    private static final class HeldRequest implements AutoCloseable {
        final CountDownLatch entered = new CountDownLatch(1);
        final CountDownLatch release = new CountDownLatch(1);
        Future<?> outcome;

        boolean isStillRunning() {
            return !outcome.isDone();
        }

        void finish() throws Exception {
            release.countDown();
            outcome.get(5, TimeUnit.SECONDS);
        }

        @Override
        public void close() throws Exception {
            finish();
        }
    }
}
