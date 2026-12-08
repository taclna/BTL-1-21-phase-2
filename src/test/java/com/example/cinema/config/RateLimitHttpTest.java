package com.example.cinema.config;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.user;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.example.cinema.modules.booking.business.BookingIdempotencyRepository;
import com.example.cinema.modules.booking.business.BookingRepository;
import com.example.cinema.modules.identity.business.UserRepository;
import com.example.cinema.modules.movie.business.MovieModuleApi;
import com.example.cinema.modules.theater.business.AuditoriumRepository;
import com.example.cinema.modules.theater.business.SeatRepository;
import com.example.cinema.modules.theater.business.ShowtimeRepository;
import com.example.cinema.shared.api.RequestIdFilter;
import io.micrometer.core.instrument.MeterRegistry;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.AutoConfigurations;
import org.springframework.boot.autoconfigure.jackson.JacksonAutoConfiguration;
import org.springframework.boot.convert.ApplicationConversionService;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

/** Exercises the limiter inside the real servlet filter chain, next to RequestIdFilter and Spring Security. */
@SpringBootTest(properties = {
        "spring.autoconfigure.exclude=org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration,org.springframework.boot.autoconfigure.security.servlet.UserDetailsServiceAutoConfiguration",
        "management.endpoint.health.group.readiness.include=readinessState",
        "cinema.movie.enabled=false",
        "cinema.rate-limit.max-concurrent-requests=1",
        "cinema.rate-limit.max-wait=0ms",
        "cinema.rate-limit.retry-after=2s"
})
@AutoConfigureMockMvc
@ActiveProfiles("test")
@Import(RateLimitHttpTest.SlowEndpoint.class)
class RateLimitHttpTest {

    @Autowired MockMvc mvc;
    @Autowired MeterRegistry meters;
    @MockitoBean(name = "userRepositoryAdapter") UserRepository users;
    @MockitoBean(name = "auditoriumRepositoryAdapter") AuditoriumRepository auditoriums;
    @MockitoBean(name = "seatRepositoryAdapter") SeatRepository seats;
    @MockitoBean(name = "showtimeRepositoryAdapter") ShowtimeRepository showtimes;
    @MockitoBean(name = "bookingRepositoryAdapter") BookingRepository bookings;
    @MockitoBean(name = "bookingIdempotencyRepositoryAdapter") BookingIdempotencyRepository idempotency;
    @MockitoBean MovieModuleApi movies;

    private final ExecutorService executor = Executors.newCachedThreadPool();

    @AfterEach
    void stopThreads() {
        SlowEndpoint.release.countDown();
        executor.shutdownNow();
    }

    @Test
    void overloadIsRejectedBeforeSecurityWithEnvelopeAndRetryAfter() throws Exception {
        Future<?> slow = holdTheOnlyPermit();
        double rejectedBefore = meters.get(ConcurrencyLimitFilter.REJECTED_METRIC).counter().count();

        // Unauthenticated, so Spring Security would answer 401 if the limiter let it through.
        MvcResult rejected = mvc.perform(get("/api/v1/bookings"))
                .andExpect(status().isTooManyRequests())
                .andExpect(header().string("Retry-After", "2"))
                .andExpect(jsonPath("$.error.code").value("TOO_MANY_REQUESTS"))
                .andReturn();
        assertThat(rejected.getResponse().getContentAsString())
                .contains(rejected.getResponse().getHeader(RequestIdFilter.HEADER));
        assertThat(meters.get(ConcurrencyLimitFilter.REJECTED_METRIC).counter().count()).isEqualTo(rejectedBefore + 1);

        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());

        SlowEndpoint.release.countDown();
        slow.get(5, TimeUnit.SECONDS);
        mvc.perform(get("/api/v1/bookings")).andExpect(status().isUnauthorized());
    }

    @Test
    void limiterCanBeSwitchedOffForTheUnlimitedRun() {
        var runner = new ApplicationContextRunner()
                // SpringApplication installs this converter ("50ms" -> Duration); a bare runner does not.
                .withInitializer(context -> context.getBeanFactory()
                        .setConversionService(ApplicationConversionService.getSharedInstance()))
                .withConfiguration(AutoConfigurations.of(JacksonAutoConfiguration.class))
                .withBean(SimpleMeterRegistry.class)
                .withUserConfiguration(RateLimitConfig.class)
                .withPropertyValues("cinema.rate-limit.max-concurrent-requests=5",
                        "cinema.rate-limit.max-wait=0ms", "cinema.rate-limit.retry-after=1s");

        runner.run(context -> assertThat(context).hasSingleBean(FilterRegistrationBean.class));
        runner.withPropertyValues("cinema.rate-limit.enabled=false")
                .run(context -> assertThat(context).doesNotHaveBean(FilterRegistrationBean.class));
    }

    private Future<?> holdTheOnlyPermit() throws Exception {
        SlowEndpoint.entered = new CountDownLatch(1);
        SlowEndpoint.release = new CountDownLatch(1);
        Future<?> slow = executor.submit(() -> {
            mvc.perform(get("/test/slow").with(user("customer"))).andExpect(status().isOk());
            return null;
        });
        assertThat(SlowEndpoint.entered.await(5, TimeUnit.SECONDS)).as("slow request should hold the permit").isTrue();
        return slow;
    }

    @TestConfiguration
    @RestController
    static class SlowEndpoint {
        static volatile CountDownLatch entered = new CountDownLatch(1);
        static volatile CountDownLatch release = new CountDownLatch(1);

        @GetMapping("/test/slow")
        String slow() throws InterruptedException {
            entered.countDown();
            release.await(10, TimeUnit.SECONDS);
            return "done";
        }
    }
}
