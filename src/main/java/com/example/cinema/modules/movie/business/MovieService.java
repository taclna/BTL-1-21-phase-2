package com.example.cinema.modules.movie.business;

import java.time.LocalDate;
import java.util.UUID;
import java.time.Instant;
import java.util.Optional;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicLong;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.cache.annotation.CacheEvict;
import org.springframework.cache.annotation.Cacheable;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

@Service 
@ConditionalOnProperty(name = "cinema.movie.enabled", havingValue = "true", matchIfMissing = true)
public class MovieService implements MovieModuleApi {
    /** One movie by id; a write evicts exactly that key after commit. */
    public static final String DETAIL_CACHE = "movie-details";
    /** Movie list pages; keys carry a generation that advances after every committed write. */
    public static final String LIST_CACHE = "movie-lists";

    private MovieRepository movieRepository;
    /*
     * A write can change any page (order, totals, filters), so list entries cannot be evicted by exact key.
     * Clearing the whole cache does not wait for loads already in progress, and such a load could store a
     * page read before the commit. Instead every key includes this generation: it only moves after commit,
     * so a page loaded before the commit lands under an old key that no later request asks for.
     */
    private final AtomicLong listGeneration = new AtomicLong();
    
    public MovieService(MovieRepository movieRepository) {
        this.movieRepository = movieRepository;
    }

    @Transactional
    public Movie create(String title, String description, Integer durationMinutes, AgeRating ageRating, LocalDate releaseDate, String posterUrl, MovieStatus status) {
        MovieValidation.validate(title, description, durationMinutes, ageRating, releaseDate, posterUrl, status);
        UUID id = UUID.randomUUID();
        Instant createdAt = Instant.now();
        Movie movie = new Movie(id, title, description, durationMinutes, ageRating, releaseDate, posterUrl, status, createdAt, createdAt, null);
        Movie saved = movieRepository.save(movie);
        advanceListGenerationAfterCommit();
        return saved;
    }

    /**
     * {@code sync = true} with exact-key eviction (as in ShowtimeService): an eviction waits for a load of the
     * same key already in progress, so a read that started before the commit cannot leave its old value behind.
     */
    @Cacheable(cacheNames = DETAIL_CACHE, key = "#movieId", condition = "#movieId != null", sync = true)
    public Optional<Movie> getById(UUID movieId) {
        if(movieId == null) {
            return Optional.empty();
        }
        else return movieRepository.findUndeletedById(movieId);
    }

    @Cacheable(cacheNames = LIST_CACHE, key = "{#root.target.listCacheGeneration(), #page, #pageSize, #status}", sync = true)
    public MoviePage list(int page, int pageSize, MovieStatus status) {
        MovieValidation.validatePage(page, pageSize);
        MoviePage result = movieRepository.findUndeleted(page, pageSize, status);
        // Cached pages are shared between requests, so the item list must not be modifiable.
        return new MoviePage(List.copyOf(result.getItems()), result.getTotalItems());
    }

    /** Part of the list cache key; see {@link #listGeneration}. */
    public long listCacheGeneration() {
        return listGeneration.get();
    }

    private void advanceListGenerationAfterCommit() {
        if (!TransactionSynchronizationManager.isSynchronizationActive()) {
            listGeneration.incrementAndGet();
            return;
        }
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override
            public void afterCommit() {
                listGeneration.incrementAndGet();
            }
        });
    }

    public Optional<MovieForShowtime> findForShowtime(UUID movieId) {
        Optional<Movie> movieOpt = movieRepository.findUndeletedById(movieId);
        if(movieOpt.isEmpty()) {
            return Optional.empty(); 
        }
        Movie movie = movieOpt.get();
        MovieForShowtime movieForShowtime = new MovieForShowtime(movie.getId(), movie.getTitle(), movie.getDurationMinutes());
        return Optional.of(movieForShowtime);
    }

    @Override
    public Optional<MovieSnapshot> findMovieForScheduling(UUID movieId) {
        Optional<MovieForShowtime> movieOpt = findForShowtime(movieId);
        if (movieOpt.isEmpty()) {
            return Optional.empty();
        }
        MovieForShowtime movie = movieOpt.get();
        return Optional.of(new MovieSnapshot(movie.getId(), movie.getDurationMinutes()));
    }

    @Transactional
    @CacheEvict(cacheNames = DETAIL_CACHE, key = "#movieId")
    public Optional<Movie> update(
            UUID movieId,
            String title,
            String description,
            Integer durationMinutes,
            AgeRating ageRating,
            LocalDate releaseDate,
            String posterUrl,
            MovieStatus status,
            Set<MovieField> providedFields) {
        MovieValidation.validatePatch(title, description, durationMinutes, ageRating, releaseDate, posterUrl, status, providedFields);
        Optional<Movie> movieOpt = movieRepository.findUndeletedByIdForUpdate(movieId);
        if (movieOpt.isEmpty()) {
            return Optional.empty();
        }
        Movie oldmovie = movieOpt.get();
        String newTitle = oldmovie.getTitle();
        if(providedFields.contains(MovieField.TITLE)) {
            newTitle = title;
        }
        String newDescription = oldmovie.getDescription();
        if(providedFields.contains(MovieField.DESCRIPTION)) {
            newDescription = description;
        }  
        Integer newDurationMinutes = oldmovie.getDurationMinutes();
        if(providedFields.contains(MovieField.DURATION_MINUTES)) {
            newDurationMinutes = durationMinutes;
        }
        AgeRating newAgeRating = oldmovie.getAgeRating();
        if(providedFields.contains(MovieField.AGE_RATING)) {
            newAgeRating = ageRating;
        }
        LocalDate newReleaseDate = oldmovie.getReleaseDate();
        if(providedFields.contains(MovieField.RELEASE_DATE)) {
            newReleaseDate = releaseDate;
        }
        String newPosterUrl = oldmovie.getPosterUrl();
        if(providedFields.contains(MovieField.POSTER_URL)) {
            newPosterUrl = posterUrl;
        }
        MovieStatus newStatus = oldmovie.getStatus();
        if(providedFields.contains(MovieField.STATUS)) {
            newStatus = status;
        }  
        Instant newcreatedAt = oldmovie.getCreatedAt();
        MovieValidation.validate(newTitle, newDescription, newDurationMinutes, newAgeRating, newReleaseDate, newPosterUrl, newStatus);
        Instant newupdatedAt = Instant.now();
        Instant newdeletedAt = oldmovie.getDeletedAt();
        Movie newmovie = new Movie(movieId, newTitle, newDescription, newDurationMinutes, newAgeRating, newReleaseDate, newPosterUrl, newStatus, newcreatedAt, newupdatedAt, newdeletedAt);
        Movie savedMovie = movieRepository.save(newmovie);
        advanceListGenerationAfterCommit();
        return Optional.of(savedMovie);
    }

    @Transactional
    @CacheEvict(cacheNames = DETAIL_CACHE, key = "#movieId")
    public boolean softDelete(UUID movieId) {
        Optional<Movie> movieOpt = movieRepository.findUndeletedByIdForUpdate(movieId);
        if (movieOpt.isEmpty()) {
            return false;
        }
        Movie oldMovie = movieOpt.get();
        Instant now = Instant.now();
        Movie deletedMovie = new Movie(
                oldMovie.getId(),
                oldMovie.getTitle(),
                oldMovie.getDescription(),
                oldMovie.getDurationMinutes(),
                oldMovie.getAgeRating(),
                oldMovie.getReleaseDate(),
                oldMovie.getPosterUrl(),
                oldMovie.getStatus(),
                oldMovie.getCreatedAt(),
                now,
                now
        );
        movieRepository.save(deletedMovie);
        advanceListGenerationAfterCommit();
        return true;
    }
}
