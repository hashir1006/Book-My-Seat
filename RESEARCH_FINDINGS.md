# Professional Movie Ticketing Research & UX Analysis (Phase 1)

**Conducted for:** BookMySeat Architecture & Implementation  
**Methodology:** Observable digital user journeys, information architectures, checkout constraints, and industry standards across leading global platforms: **BookMyShow**, **AMC Theatres**, **Fandango**, and **Flicks**.

---

## 1. Deep-Dive Platform Analyses

### 1.1 BookMyShow (India)
* **Core Problem Solved:** High-density movie discovery, multi-lingual filtering, and rapid seat selection for complex multi-screen theater multiplexes.
* **Observed User Journey:**
  1. *Location & City Selection:* Header detects/prompts city; updates all movie listings, languages, and cinema circuits accordingly.
  2. *Movie Detail Hub:* High-impact hero banner with primary poster, embedded trailer modal, certification tag (U, UA, A), runtime, formats (2D, 3D, IMAX 4DX), genre chips, and audio languages.
  3. *Ratings & Verified Feedback:* Display of aggregate audience rating percentage alongside user reviews. Only registered users who booked tickets for that film receive prompt badges.
  4. *Theater & Showtime Matrix:* Filter by date carousel (today + 6 days), price bands, formats, and show timings (Morning, Afternoon, Evening, Night). Cinema listings display filling status ("Available", "Fast Filling", "Almost Full").
  5. *Seat Layout & Tiered Pricing:* Screen location clearly indicated ("All Eyes This Way"). Seats grouped by pricing tiers (e.g., Recliner ₹350, Prime ₹220, Classic ₹150). Contiguous seat selection is enforced to eliminate orphan single seats.
  6. *Order Review & Add-ons:* Add-on concessions (optional), convenience fees and GST itemized, promo codes input.
  7. *Ticket Confirmation:* Dynamic M-Ticket generation with QR code and booking reference.
* **Interface & Responsive Behavior:** Sticky bottom action bar ("Book Tickets") on mobile viewports; grid-to-flex transitions; modal trailer player using responsive 16:9 iframe.
* **Error & Edge States:** Seat collision handling (if seat claimed simultaneously, flashes inline toast without reloading page); session timeout alert.

---

### 1.2 AMC Theatres (United States)
* **Core Problem Solved:** Premium reserved auditorium seating, loyalty rewards integration (AMC Stubs), and frictionless inventory hold.
* **Observed User Journey:**
  1. *Theater-First or Movie-First Discovery:* Quick toggle between nearby theaters or currently playing films.
  2. *Interactive Auditorium Map:* Full visual floor plan with wheelchair spaces and companion seating clearly identified with standard universal icons.
  3. *Strict Countdown Hold:* Once seats are selected, a prominent countdown timer (typically 5–8 minutes) begins. A sticky countdown header keeps the remaining time visible across all checkout steps.
  4. *Ticket Category Assignment:* Selected seats must be assigned ticket categories (Adult, Child, Senior) with real-time price re-calculation.
  5. *Payment Flow:* Strict inventory lock released immediately if the countdown expires, automatically redirecting the user with an informative "Session Expired" alert to prevent inventory lock-in.
* **Accessibility & Usability (WCAG Compliance):**
  - Dedicated aria-labels for each seat in the grid (e.g., `aria-label="Row D Seat 7, Standard Reserved, $14.99"`).
  - Explicit high-contrast borders distinguishing available, selected, and reserved states.
  - Companion seats programmatically flagged with warnings about accessibility eligibility.

---

### 1.3 Fandango (United States)
* **Core Problem Solved:** Comprehensive movie guide, trailer showcase, and trusted review aggregation ("Verified Audience").
* **Observed User Journey:**
  1. *Media-Rich Detail Page:* Prominently features official theatrical trailers and video clips directly tied to Rotten Tomatoes scores (Tomatometer & Popcornmeter).
  2. *Cast & Crew Deep Dive:* Detailed character roles, actor headshots, and comprehensive filmographies linking related titles.
  3. *Verified Booking Review Badge:* To combat review bombing, reviews are explicitly marked with a **"Verified Booking"** badge, granted strictly when a purchase is verified on Fandango for that screening.
  4. *Moderation & Reporting:* Community reporting options on reviews for spam, profanity, or spoilers, triggering moderation workflows.
* **Interface Patterns:** Clean card-based design with micro-interactions on hover, structured schema.org markup for rich search results, and clear categorization of currently playing vs. upcoming releases.

---

### 1.4 Flicks (AU / NZ / UK)
* **Core Problem Solved:** Curated editorial discovery, critic recommendations, and clean multi-cinema session schedules.
* **Observed User Journey:**
  1. *Editorial Curation:* Blends algorithmically recommended titles with staff picks, festival highlights, and genre spotlights.
  2. *Screening Discovery:* Ultra-fast filterable schedule index allowing users to sort by cinema chain, format, and time of day.
  3. *Clean Typography & Information Density:* High-legibility, minimalist layout emphasizing critical screening attributes (audio format, screen aspect, sub/dub versions).

---

## 2. Professional Ticketing Comparison Matrix

| Capability / Pattern | BookMyShow | AMC Theatres | Fandango | Flicks | BookMySeat Target Implementation |
|---|---|---|---|---|---|
| **Trailer Integration** | Modal 16:9 YouTube/CDN embed | Inline & modal HD player | Embedded high-res trailer player | Embedded trailer previews | Responsive, sanitized YouTube embed with regex validation |
| **Movie Metadata** | Certification, Language, Runtime, Formats | Rating, Runtime, Special Formats | Full cast, crew, synopsis, trivia | Editorial notes, genres, certifications | Full metadata (Genre, Lang, Age cert, Runtime, Release date) |
| **Poster Gallery** | Primary + horizontal backdrop | Primary poster + screen backdrop | Primary poster + photo gallery | Clean key art | Primary poster + multiple gallery stills model |
| **Seat Locking / Hold** | Session hold with timeout | Strict countdown timer (5–8 min) | Temporary hold during checkout | Directs to cinema partners | 2-minute TTL reservation hold with auto-release |
| **Audience Reviews** | User reviews & % rating | Loyalty member reviews | "Verified Booking" badge | Critic reviews & audience scores | 1–5 Star Rating + "Verified Viewer" badge for confirmed attendees |
| **Review Moderation** | Automated filter | Moderated user feedback | User reporting + staff moderation | Staff editorial review | User flag/report system + Django admin moderation queue |
| **Recommendations** | Similar by genre & language | Based on viewing history | Recommended titles | Curated editorial lists | Genre/Language similarity + Trending based on booking volume |
| **Seat Map Accessibility** | Color-coded grid | WCAG compliant, aria-labels | Accessible seat legend | Cinema-specific | Keyboard-navigable, screen-reader friendly seat map with aria tags |

---

## 3. Feature Prioritization & Mapping to BookMySeat Tasks

1. **High Priority / Foundation (Task 1 & 2):**
   - Rich movie metadata (Genre, Language, Age Certification, Cast, YouTube Trailer with strict sanitization).
   - "Verified Viewer" badge on reviews: strictly restricted to users with a confirmed booking and past showtime.
   - Interactive seating map with real-time state distinction (`Available`, `Selected`, `Reserved`, `Booked`).
   - Concurrency-safe seat reservation with 2-minute TTL expiry and transactional locking (`select_for_update`).
2. **Medium Priority / Transaction & Discovery (Task 3 & 5):**
   - Payment gateway lifecycle (Pending → Verified Success / Failed / Expired) with webhook signature verification.
   - Advanced multi-facet discovery (Search + Genre + Language + City + Rating + Show Date/Time + Sorting).
3. **High Value / Enterprise & Operations (Task 4 & 6):**
   - Staff Analytics Dashboard (daily/monthly revenue, theater occupancy, peak booking hours, CSV export).
   - Celery + Redis asynchronous PDF ticket generation with verifiable QR code.
