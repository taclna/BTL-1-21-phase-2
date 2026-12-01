package com.example.cinema.integration;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.catchThrowable;
import static org.awaitility.Awaitility.await;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.user;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.patch;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.example.cinema.modules.movie.business.AgeRating;
import com.example.cinema.modules.movie.business.Movie;
import com.example.cinema.modules.movie.business.MovieField;
import com.example.cinema.modules.movie.business.MovieRepository;
import com.example.cinema.modules.movie.business.MovieService;
import com.example.cinema.modules.movie.business.MovieStatus;
import io.micrometer.core.instrument.MeterRegistry;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.invocation.InvocationOnMock;
import org.mockito.stubbing.Answer;
import org.springframework.aop.framework.Advised;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.cache.CacheManager;
import org.springframework.cache.interceptor.CacheInterceptor;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.transaction.interceptor.TransactionInterceptor;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

/**
 * Phase 2, experiment E2 (Movie part): on one instance the cache must serve repeated reads and must
 * never show data older than the last committed Admin write.
 */
@Testcontainers
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
class MovieCacheIntegrationTest {

    private static final long LIMIT_SECONDS = 10;

    @Container
    @ServiceConnection
    static final PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:17-alpine");

    @Autowired MockMvc mvc;
    @Autowired MovieService movies;
    @Autowired CacheManager cacheManager;
    @Autowired MeterRegistry meters;
    @Autowired JdbcTemplate jdbc;
    @MockitoSpyBean MovieRepository repository;

    private final ExecutorService executor = Executors.newCachedThreadPool();

    @BeforeEach
    void clearState() {
        cacheManager.getCacheNames().forEach(name -> cacheManager.getCache(name).clear());
        // Soft delete keeps rows, so a clean table keeps list totals predictable between tests.
        jdbc.update("UPDATE movies SET deleted_at = now() WHERE deleted_at IS NULL");
    }

    @AfterEach
    void stopThreads() {
        executor.shutdownNow();
    }

    @Test
    void repeatedDetailReadsHitTheDatabaseOnce() throws Exception {
        Movie movie = create("Detail");
        clearInvocations(repository);

        expectTitle(movie.getId(), "Detail");
        expectTitle(movie.getId(), "Detail");

        verify(repository, times(1)).findUndeletedById(movie.getId());
    }

    @Test
    void repeatedListReadsHitTheDatabaseOnce() throws Exception {
        create("Listed");
        clearInvocations(repository);

        expectFirstListTitle("Listed", 1);
        expectFirstListTitle("Listed", 1);

        verify(repository, times(1)).findUndeleted(1, 20, null);
    }

    @Test
    void createdMovieIsListedOnTheNextRead() throws Exception {
        expectListTotal(0);

        mvc.perform(post("/api/v1/admin/movies").with(user("admin").roles("ADMIN"))
                .contentType(MediaType.APPLICATION_JSON).content("""
                        {"title":"Created","description":"Cache test","durationMinutes":120,
                         "ageRating":"P","releaseDate":"2026-10-01","status":"NOW_SHOWING"}
                        """)).andExpect(status().isCreated());

        expectFirstListTitle("Created", 1);
    }

    @Test
    void updatedMovieIsVisibleInDetailAndListOnTheNextRead() throws Exception {
        Movie movie = create("Before");
        expectTitle(movie.getId(), "Before");
        expectFirstListTitle("Before", 1);

        mvc.perform(patch("/api/v1/admin/movies/{id}", movie.getId()).with(user("admin").roles("ADMIN"))
                .contentType(MediaType.APPLICATION_JSON).content("{\"title\":\"After\"}"))
                .andExpect(status().isOk());

        expectTitle(movie.getId(), "After");
        expectFirstListTitle("After", 1);
    }

    @Test
    void deletedMovieDisappearsFromDetailAndListOnTheNextRead() throws Exception {
        Movie movie = create("Deleted");
        expectTitle(movie.getId(), "Deleted");
        expectListTotal(1);

        mvc.perform(delete("/api/v1/admin/movies/{id}", movie.getId()).with(user("admin").roles("ADMIN")))
                .andExpect(status().isNoContent());

        mvc.perform(get("/api/v1/movies/{id}", movie.getId())).andExpect(status().isNotFound());
        expectListTotal(0);
    }

    @Test
    void statusFilterSeesAStatusChangeOnTheNextRead() throws Exception {
        Movie movie = create("Filtered");
        expectStatusTotal(MovieStatus.ENDED, 0);

        movies.update(movie.getId(), null, null, null, null, null, null, MovieStatus.ENDED, Set.of(MovieField.STATUS));

        expectStatusTotal(MovieStatus.ENDED, 1);
        expectStatusTotal(MovieStatus.NOW_SHOWING, 0);
    }

    @Test
    void rejectedUpdateKeepsServingTheCommittedMovie() throws Exception {
        Movie movie = create("Kept");
        expectTitle(movie.getId(), "Kept");

        mvc.perform(patch("/api/v1/admin/movies/{id}", movie.getId()).with(user("admin").roles("ADMIN"))
                .contentType(MediaType.APPLICATION_JSON).content("{\"title\":\"\"}"))
                .andExpect(status().isUnprocessableEntity());

        expectTitle(movie.getId(), "Kept");
        expectFirstListTitle("Kept", 1);
    }

    @Test
    void detailLoadStartedBeforeAnUpdateCannotLeaveOldDataBehind() throws Exception {
        Movie movie = create("Old");
        var slow = new SlowRead();
        doAnswer(slow).when(repository).findUndeletedById(movie.getId());

        Future<?> reader = executor.submit(() -> movies.getById(movie.getId()));
        slow.awaitRead();
        Future<?> writer = executor.submit(() -> rename(movie, "New"));
        awaitCommittedTitle(movie, "New");
        slow.finish(reader, writer);

        expectTitle(movie.getId(), "New");
    }

    @Test
    void listLoadStartedBeforeAnUpdateCannotLeaveOldDataBehind() throws Exception {
        Movie movie = create("Old");
        var slow = new SlowRead();
        doAnswer(slow).when(repository).findUndeleted(anyInt(), anyInt(), isNull());

        Future<?> reader = executor.submit(() -> movies.list(1, 20, null));
        slow.awaitRead();
        Future<?> writer = executor.submit(() -> rename(movie, "New"));
        awaitCommittedTitle(movie, "New");
        slow.finish(reader, writer);

        expectFirstListTitle("New", 1);
    }

    @Test
    void listLoadStartedBeforeACreationCannotHideTheNewMovie() throws Exception {
        var slow = new SlowRead();
        doAnswer(slow).when(repository).findUndeleted(anyInt(), anyInt(), isNull());

        Future<?> reader = executor.submit(() -> movies.list(1, 20, null));
        slow.awaitRead();
        Future<?> writer = executor.submit(() -> create("Fresh"));
        await().atMost(LIMIT_SECONDS, TimeUnit.SECONDS).until(() -> jdbc.queryForObject(
                "select count(*) from movies where title = 'Fresh' and deleted_at is null", Integer.class) == 1);
        slow.finish(reader, writer);

        expectFirstListTitle("Fresh", 1);
    }

    @Test
    void cachedPagesCannotBeModifiedByCallers() {
        create("Immutable");
        List<Movie> items = movies.list(1, 20, null).getItems();
        assertThat(items).hasSize(1);
        assertThat(catchThrowable(items::clear))
                .isInstanceOf(UnsupportedOperationException.class);
    }

    @Test
    void cacheInterceptorRunsOutsideTheTransactionSoEvictionFollowsCommit() {
        List<Class<?>> chain = new ArrayList<>();
        for (var advisor : ((Advised) movies).getAdvisors()) {
            chain.add(advisor.getAdvice().getClass());
        }
        assertThat(chain).contains(CacheInterceptor.class, TransactionInterceptor.class);
        assertThat(chain.indexOf(CacheInterceptor.class)).isLessThan(chain.indexOf(TransactionInterceptor.class));
    }

    @Test
    void hitRatioIsExportedForObservability() throws Exception {
        Movie movie = create("Metrics");
        double before = hits(MovieService.DETAIL_CACHE);

        expectTitle(movie.getId(), "Metrics");
        expectTitle(movie.getId(), "Metrics");

        assertThat(hits(MovieService.DETAIL_CACHE)).isEqualTo(before + 1);
        assertThat(meters.get("cache.gets").tag("cache", MovieService.LIST_CACHE).functionCounters()).isNotEmpty();
    }

    private double hits(String cache) {
        return meters.get("cache.gets").tag("cache", cache).tag("result", "hit").functionCounter().count();
    }

    private Movie create(String title) {
        return movies.create(title, "Cache test", 120, AgeRating.P, LocalDate.of(2026, 10, 1), null,
                MovieStatus.NOW_SHOWING);
    }

    private void rename(Movie movie, String title) {
        movies.update(movie.getId(), title, null, null, null, null, null, null, Set.of(MovieField.TITLE));
    }

    private void awaitCommittedTitle(Movie movie, String title) {
        await().atMost(LIMIT_SECONDS, TimeUnit.SECONDS).until(() -> title.equals(
                jdbc.queryForObject("select title from movies where id = ?", String.class, movie.getId())));
    }

    private void expectTitle(UUID id, String title) throws Exception {
        mvc.perform(get("/api/v1/movies/{id}", id))
                .andExpect(status().isOk()).andExpect(jsonPath("$.data.title").value(title));
    }

    private void expectFirstListTitle(String title, int total) throws Exception {
        mvc.perform(get("/api/v1/movies").param("page", "1").param("pageSize", "20"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data[0].title").value(title))
                .andExpect(jsonPath("$.meta.totalItems").value(total));
    }

    private void expectListTotal(int total) throws Exception {
        mvc.perform(get("/api/v1/movies").param("page", "1").param("pageSize", "20"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.meta.totalItems").value(total));
    }

    private void expectStatusTotal(MovieStatus status, int total) throws Exception {
        mvc.perform(get("/api/v1/movies").param("page", "1").param("pageSize", "20").param("status", status.name()))
                .andExpect(status().isOk()).andExpect(jsonPath("$.meta.totalItems").value(total));
    }

    /** Reads the real value, then holds it back until the concurrent write has committed. */
    private static final class SlowRead implements Answer<Object> {
        private final CountDownLatch read = new CountDownLatch(1);
        private final CountDownLatch release = new CountDownLatch(1);

        @Override
        public Object answer(InvocationOnMock invocation) throws Throwable {
            Object value = invocation.callRealMethod();
            if (read.getCount() > 0) {
                read.countDown();
                assertThat(release.await(LIMIT_SECONDS, TimeUnit.SECONDS)).isTrue();
            }
            return value;
        }

        void awaitRead() throws InterruptedException {
            assertThat(read.await(LIMIT_SECONDS, TimeUnit.SECONDS)).isTrue();
        }

        void finish(Future<?> reader, Future<?> writer) throws Exception {
            // Lets an eviction that does not wait for the load run first, so a regression is caught.
            Thread.sleep(300);
            release.countDown();
            reader.get(LIMIT_SECONDS, TimeUnit.SECONDS);
            writer.get(LIMIT_SECONDS, TimeUnit.SECONDS);
        }
    }
}
