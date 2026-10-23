# Task 5: Movie Discovery and Advanced Search Implementation Plan & Architecture

**Feature:** Movie Discovery, Multi-Facet Filters, Full-Text Search, Sorts, Pagination, and Personalized Recommendations  
**Project:** BookMySeat (BookMyShow Clone Training Project)  
**Django Version:** 6.1.2 | **Python Version:** 3.13.7  
**Baseline Git Commit:** `b9d741c9581c35981bd4d3fd93048799214b4f69`  
**Baseline Regression Test Suite:** 48 passing tests (`Ran 48 tests in 168.015s, OK`)

---

## 1. Existing Architecture & Audit Findings

### 1.1 Persisted Data Models & Relationships
- **`Movie`** ([movies/models.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/models.py)):
  - Fields: `name`, `image`, `rating`, `cast`, `description`, `trailer_url`, `release_date`, `duration_minutes`, `age_certification`, `is_published`, `average_rating`, `rating_count`, `created_at`.
  - Relationships: `genres` (ManyToMany to `Genre`), `languages` (ManyToMany to `Language`), `cast_members` (ManyToMany to `CastMember`), `gallery_posters` (OneToMany to `MoviePoster`).
- **`Theater`**:
  - Fields: `name`, `movie` (ForeignKey to `Movie`), `time` (DateTimeField), `city` (`CharField(max_length=100, default='Mumbai', db_index=True)`).
- **`Screen`**:
  - Fields: `theater` (ForeignKey to `Theater`), `name`, `seating_capacity`.
- **`ShowSchedule`**:
  - Fields: `movie` (ForeignKey to `Movie`), `screen` (ForeignKey to `Screen`), `start_time` (DateTimeField), `price` (DecimalField default 200.00).
- **`Seat`**:
  - Fields: `theater` (ForeignKey to `Theater`), `seat_number`, `is_booked` (BooleanField default False).
- **`ShowSeat`**:
  - Fields: `theater` (ForeignKey to `Theater`), `seat` (ForeignKey to `Seat`), `status` (`AVAILABLE`/`RESERVED`/`BOOKED`), `price` (DecimalField default 250.00).
- **`Booking`**:
  - Fields: `user`, `seat`, `movie`, `theater`, `reservation`, `payment`, `status` (`CONFIRMED`/`CANCELLED`), `booking_reference`, `booked_at`.
- **`PaymentTransaction`**:
  - Fields: `user`, `reservation`, `amount`, `status` (`PENDING`/`PAID`/`FAILED`/`CANCELLED`/`REFUND_PENDING`/`REFUNDED`).

### 1.2 Identified Feature Gaps in Existing Catalogue
1. **Search**: Currently searches only title, cast, and description without title-specific matching, whitespace trimming, or dedicated query preservation in pagination.
2. **Filters**:
   - Genre and Language filters exist in basic form, but lack multi-facet composition with City, Theater, Rating, Release Date, and Showtime Availability.
   - No City filter (even though `Theater.city` is present in the schema with `db_index=True`).
   - No Theater filter.
   - No Release Date / Period filter (Upcoming, In Theaters, Past Releases).
   - No Minimum Rating filter.
   - No Showtime Availability filter (verifying scheduled upcoming shows with sellable seat inventory).
3. **Sorting**: No sort options exist in `movie_list` (defaults to static model ordering `-release_date`, `-id`). Lacks Popularity (confirmed bookings), Newest Release, Rating, and Ticket Price sorts.
4. **Result Count & Pagination**: Currently unpaginated; all movies load simultaneously. No matching distinct result count display.
5. **Personalized Recommendations & Recent Views**:
   - Detail view has basic similar/trending movies, but no user-specific personalized recommendations across catalog based on user's actual confirmed booking history.
   - No recent view tracking model or session history exists.

---

## 2. Technical Design & Data Definitions

### 2.1 Search Specification
- **Parameter:** `search` (GET).
- **Logic:** Case-insensitive match on `name__icontains=search_term.strip()`.
- **Publication Rule:** Public discovery strictly requires `is_published=True`.
- **Fallback / Empty State:** Clear empty state UI with "No movies matching your criteria", quick suggestions, and "View All Movies" reset button.

### 2.2 Multi-Facet Composable Filters
All filters are composable via Django ORM `QuerySet.filter()` with `distinct()`:

| Filter | GET Parameter | Schema Field & Query Logic |
|---|---|---|
| **Genre** | `genre` (slug) | `genres__slug=genre_slug` |
| **Language** | `lang` (code) | `languages__code__iexact=language_code` |
| **City** | `city` (name) | `theaters__city__iexact=city_name` (joined through scheduled screenings) |
| **Theater** | `theater` (name) | `theaters__name__iexact=theater_name` (respecting selected city) |
| **Release Date** | `release_period` | Presets: `upcoming` (`release_date__gt=today`), `now_playing` (`release_date__lte=today`), `last_30_days` (`release_date__range=(today-30, today)`), or custom `release_from` / `release_to`. |
| **Minimum Rating** | `rating_min` (e.g. 1–5) | `average_rating__gte=rating_min` (unrated movies with 0 reviews are excluded from minimum-rating thresholds). |
| **Showtime Availability** | `available_shows` (`1` / `true`) | Movies having at least one upcoming show (`theaters__time__gte=now`) with available sellable seats (`theaters__show_seats__status='AVAILABLE'`). |

### 2.3 Strict Sorting Rules & Allowlist
- **Allowlist of Sort Keys:**
  - `popularity`: Orders by confirmed ticket bookings:
    `annotate(popular_tickets=Count('bookings', filter=Q(bookings__status='CONFIRMED'), distinct=True)).order_by('-popular_tickets', '-average_rating', '-release_date', '-id')`
  - `newest`: `order_by(F('release_date').desc(nulls_last=True), '-id')`
  - `rating`: `order_by('-average_rating', '-rating_count', '-id')`
  - `price_asc`: Lowest upcoming ticket price:
    `annotate(lowest_price=Min('theaters__show_seats__price', filter=Q(theaters__time__gte=now, theaters__show_seats__status='AVAILABLE'))).order_by(F('lowest_price').asc(nulls_last=True), '-id')`
  - `price_desc`: `order_by(F('lowest_price').desc(nulls_last=True), '-id')`
  - Default: `popularity` if active search/filter, else `newest`.

### 2.4 Recent View Tracking Model (`UserMovieView`)
To support personalized recommendations without third-party services:
```python
class UserMovieView(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='recent_views', null=True, blank=True)
    session_key = models.CharField(max_length=40, blank=True, null=True, db_index=True)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='user_views')
    viewed_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        ordering = ['-viewed_at']
        indexes = [
            models.Index(fields=['user', '-viewed_at']),
            models.Index(fields=['session_key', '-viewed_at']),
        ]
        unique_together = [('user', 'movie')]
```
- **Privacy & Deduplication:**
  - Authenticated: `update_or_create(user=request.user, movie=movie)` updates `viewed_at`.
  - Anonymous: Uses `session_key` with session list cap (max 10 items).
  - Trims to 10 most recent views per user to avoid database bloat.
  - Zero sensitive data stored.

### 2.5 Multi-Signal Recommendation Engine
Function: `get_personalized_recommendations(user, session_key, current_movie=None, limit=6)`:
1. **Purchase Signal (High Confidence):**
   - Query user's confirmed bookings: `Booking.objects.filter(user=user, status='CONFIRMED')`.
   - Identify user's booked genres and languages.
2. **Browsing Signal (Recent Interest):**
   - Query user's recent movie views (`UserMovieView`).
   - Identify viewed genres and languages.
3. **Scoring Strategy:**
   - Candidate movies: `Movie.objects.filter(is_published=True)`.
   - Exclude `current_movie` (if on detail page).
   - Score candidates based on:
     - Matching booked genre: +3 points
     - Matching viewed genre: +2 points
     - Matching booked language: +1 point
     - Average rating: +0.2 * rating
     - Platform popularity: +0.1 * min(confirmed_tickets, 20)
4. **Cold-Start Fallback (New User / Anonymous without history):**
   - Returns top published movies ranked by confirmed bookings and rating.
   - Zero invented preferences or synthetic data.

### 2.6 Dynamic Result Count & Distinct Pagination
- Distinct count: `distinct_count = movies.distinct().count()`.
- Django `Paginator`: 12 items per page.
- URL query parameter preservation: template tag or helper function `preserve_query_params` to retain `search`, `genre`, `lang`, `city`, `theater`, `rating_min`, `release_period`, `showtime`, and `sort` across page transitions.

---

## 3. Database & Query Performance Plan
- Avoid N+1 queries by using `select_related()` and `prefetch_related('genres', 'languages')`.
- Use conditional aggregation (`filter=Q(...)`) in annotations to prevent join cross-product multiplication.
- Migration `0006`: Add `UserMovieView` model and index on `UserMovieView(user, -viewed_at)`.
- Check query counts using `assertNumQueries` or `CaptureQueriesContext`.

---

## 4. Test Strategy
Add `MovieDiscoveryTests` in `movies/tests.py` testing:
1. Full and partial title search (case-insensitive).
2. Empty search handling and unpublished movie exclusion.
3. Genre and Language filtering.
4. City filtering (matching movies with scheduled screenings in specified city).
5. Theater filtering (matching movies at specified theater).
6. Release date period filtering (upcoming vs now playing).
7. Minimum rating filter (handling unrated movies safely).
8. Showtime availability filtering (only movies with upcoming shows and available seats).
9. Filter composition (combining search + genre + city + rating simultaneously).
10. Sorting by Popularity (confirmed bookings), Newest release, Rating, and Price.
11. Pagination and URL query parameter preservation.
12. Recent view recording and deduplication.
13. Personalized recommendations based on booking history and view history.
14. Cold-start fallback recommendations for new users.
15. Full regression check on Tasks 1–4.

---

## 5. Implementation Steps
1. [x] Create `TASK5_PLAN.md` prior to code changes.
2. [x] Add `UserMovieView` model in [movies/models.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/models.py) and create/apply migration `0006_usermovieview.py`.
3. [x] Create discovery, multi-facet filtering, sorting, and recommendation algorithms in `movies/discovery.py`.
4. [x] Update `movie_list` and `movie_detail` views in [movies/views.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/views.py).
5. [x] Build responsive discovery UI in [templates/movies/movie_list.html](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/templates/movies/movie_list.html) with search, multi-facet filters, sorting, matching count, pagination controls, and recommended cards.
6. [x] Add 11 automated unit & integration tests (`MovieDiscoveryTests`) to [movies/tests.py](file:///c:/Users/hashir/OneDrive/Desktop/MHSSCE/Projects/djnago-bookmyshow-clone-main/movies/tests.py).
7. [x] Execute automated tests and resolve template guard issues (11/11 tests passing in 21.487s).
8. [x] Run full regression suite across Tasks 1–5 (59/59 tests passing in 197.988s).
9. [x] Verify database preservation (`db.sqlite3` records intact).
10. [x] Update documentation (`TEST_RESULTS.md`, `INTERNSHIP_PROGRESS.md`, `INTERNSHIP_ROADMAP.md`).
11. [x] Commit and lock Task 5.

---

## 6. Verification & Test Evidence
* `python manage.py check`: 0 issues identified.
* `python manage.py test movies.tests.MovieDiscoveryTests`: 11 passed (21.487s, OK).
* `python manage.py test movies`: 59 passed (197.988s, OK).
* `db.sqlite3` state verified: Users: 1, Movies: 5, Theaters: 3, Seats: 6, ShowSeats: 6, Bookings: 5, Payments: 0, Reservations: 0.
* Task 5 Status: **COMPLETED & LOCKED**. Do not start Task 6.
