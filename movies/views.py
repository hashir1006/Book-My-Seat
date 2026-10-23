from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Avg
from django.utils import timezone
from .models import (
    Movie, Theater, Seat, Booking,
    Review, ReviewReport, Genre, Language, ShowSchedule
)
from .forms import ReviewForm, ReviewReportForm


def movie_list(request):
    search_query = request.GET.get('search', '').strip()
    genre_slug = request.GET.get('genre', '').strip()
    language_code = request.GET.get('lang', '').strip()

    movies = Movie.objects.filter(is_published=True).prefetch_related('genres', 'languages')

    if search_query:
        movies = movies.filter(
            Q(name__icontains=search_query) |
            Q(cast__icontains=search_query) |
            Q(description__icontains=search_query)
        )

    if genre_slug:
        movies = movies.filter(genres__slug=genre_slug)

    if language_code:
        movies = movies.filter(languages__code__iexact=language_code)

    all_genres = Genre.objects.all()
    all_languages = Language.objects.all()

    context = {
        'movies': movies,
        'search_query': search_query,
        'selected_genre': genre_slug,
        'selected_lang': language_code,
        'genres': all_genres,
        'languages': all_languages,
    }
    return render(request, 'movies/movie_list.html', context)


def movie_detail(request, movie_id):
    movie = get_object_or_404(
        Movie.objects.prefetch_related(
            'genres', 'languages', 'cast_members', 'gallery_posters',
            'reviews__user'
        ),
        id=movie_id
    )

    theaters = Theater.objects.filter(movie=movie).prefetch_related('seats')
    schedules = ShowSchedule.objects.filter(
        movie=movie,
        start_time__gte=timezone.now()
    ).select_related('screen__theater').order_by('start_time')

    reviews = movie.reviews.all().select_related('user')
    user_review = None
    can_review = False
    eligibility_reason = ""

    if request.user.is_authenticated:
        user_review = reviews.filter(user=request.user).first()
        if user_review:
            can_review = False
            eligibility_reason = "You have already reviewed this movie."
        else:
            # Check for confirmed eligible booking where show time has passed
            has_booking = Booking.objects.filter(user=request.user, movie=movie).exists()
            has_completed_show = Booking.objects.filter(
                user=request.user,
                movie=movie,
                theater__time__lte=timezone.now()
            ).exists()

            if has_completed_show:
                can_review = True
            elif has_booking:
                can_review = False
                eligibility_reason = "Your screening is in the future. You can submit a review once your show has completed."
            else:
                can_review = False
                eligibility_reason = "Only viewers with a confirmed booking and completed screening may leave a verified review."

    # Rating distribution breakdown
    total_reviews = reviews.count()
    rating_breakdown = {i: 0 for i in range(1, 6)}
    for r in reviews:
        if 1 <= r.rating <= 5:
            rating_breakdown[r.rating] += 1

    # Recommendation 1: Similar Movies (same genre or language, excluding current)
    similar_movies = Movie.objects.filter(
        is_published=True,
        genres__in=movie.genres.all()
    ).exclude(id=movie.id).distinct().order_by('-average_rating')[:6]

    if not similar_movies.exists() and movie.languages.exists():
        similar_movies = Movie.objects.filter(
            is_published=True,
            languages__in=movie.languages.all()
        ).exclude(id=movie.id).distinct().order_by('-average_rating')[:6]

    # Recommendation 2: Trending Movies (most bookings)
    trending_movies = Movie.objects.filter(
        is_published=True
    ).annotate(
        booking_count=Count('bookings')
    ).exclude(id=movie.id).order_by('-booking_count', '-average_rating')[:6]

    # Recommendation 3: Recently Released Movies
    recently_released = Movie.objects.filter(
        is_published=True,
        release_date__isnull=False
    ).exclude(id=movie.id).order_by('-release_date')[:6]

    review_form = ReviewForm()
    report_form = ReviewReportForm()

    context = {
        'movie': movie,
        'theaters': theaters,
        'schedules': schedules,
        'reviews': reviews,
        'user_review': user_review,
        'can_review': can_review,
        'eligibility_reason': eligibility_reason,
        'total_reviews': total_reviews,
        'rating_breakdown': rating_breakdown,
        'similar_movies': similar_movies,
        'trending_movies': trending_movies,
        'recently_released': recently_released,
        'review_form': review_form,
        'report_form': report_form,
        'youtube_embed_url': movie.get_youtube_embed_url(),
    }
    return render(request, 'movies/movie_detail.html', context)


@login_required(login_url='/login/')
def submit_review(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id)
    if request.method != 'POST':
        return redirect('movie_detail', movie_id=movie.id)

    # Check if user already reviewed
    if Review.objects.filter(movie=movie, user=request.user).exists():
        messages.warning(request, "You have already submitted a review for this movie. You can edit your existing review.")
        return redirect('movie_detail', movie_id=movie.id)

    # Strictly enforce eligibility check: confirmed booking + completed show
    has_completed_show = Booking.objects.filter(
        user=request.user,
        movie=movie,
        theater__time__lte=timezone.now()
    ).exists()

    if not has_completed_show:
        messages.error(request, "Review submission requires a confirmed booking with a completed showtime. Your attendance could not be verified.")
        return redirect('movie_detail', movie_id=movie.id)

    form = ReviewForm(request.POST)
    if form.is_valid():
        review = form.save(commit=False)
        review.movie = movie
        review.user = request.user
        review.is_verified_viewer = True  # Verified by database booking record
        review.save()
        messages.success(request, "Thank you! Your verified review has been posted.")
    else:
        messages.error(request, "Please correct the errors below to submit your review.")

    return redirect('movie_detail', movie_id=movie.id)


@login_required(login_url='/login/')
def edit_review(request, review_id):
    review = get_object_or_404(Review, id=review_id)
    if review.user != request.user:
        raise PermissionDenied("You do not have permission to edit this review.")

    if request.method == 'POST':
        form = ReviewForm(request.POST, instance=review)
        if form.is_valid():
            form.save()
            messages.success(request, "Your review has been updated successfully.")
            return redirect('movie_detail', movie_id=review.movie.id)
    else:
        form = ReviewForm(instance=review)

    return render(request, 'movies/review_edit.html', {'form': form, 'review': review})


@login_required(login_url='/login/')
def report_review(request, review_id):
    review = get_object_or_404(Review, id=review_id)
    if request.method != 'POST':
        return redirect('movie_detail', movie_id=review.movie.id)

    # Prevent duplicate report from same user
    if ReviewReport.objects.filter(review=review, reporter=request.user).exists():
        messages.warning(request, "You have already submitted a report for this review. Our staff is reviewing it.")
        return redirect('movie_detail', movie_id=review.movie.id)

    form = ReviewReportForm(request.POST)
    if form.is_valid():
        report = form.save(commit=False)
        report.review = review
        report.reporter = request.user
        report.save()
        messages.success(request, "Thank you. Your report has been submitted to staff moderators.")
    else:
        messages.error(request, "Unable to submit report. Please select a valid reason.")

    return redirect('movie_detail', movie_id=review.movie.id)


# Backward-compatible existing views preserved
def theater_list(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id)
    theater = Theater.objects.filter(movie=movie)
    return render(request, 'movies/theater_list.html', {'movie': movie, 'theaters': theater})


@login_required(login_url='/login/')
def book_seats(request, theater_id):
    theaters = get_object_or_404(Theater, id=theater_id)
    seats = Seat.objects.filter(theater=theaters)
    if request.method == 'POST':
        selected_Seats = request.POST.getlist('seats')
        error_seats = []
        if not selected_Seats:
            return render(request, "movies/seat_selection.html", {'theaters': theaters, "seats": seats, 'error': "No seat selected"})
        for seat_id in selected_Seats:
            seat = get_object_or_404(Seat, id=seat_id, theater=theaters)
            if seat.is_booked:
                error_seats.append(seat.seat_number)
                continue
            try:
                Booking.objects.create(
                    user=request.user,
                    seat=seat,
                    movie=theaters.movie,
                    theater=theaters
                )
                seat.is_booked = True
                seat.save()
            except IntegrityError:
                error_seats.append(seat.seat_number)
        if error_seats:
            error_message = f"The following seats are already booked: {', '.join(error_seats)}"
            return render(request, 'movies/seat_selection.html', {'theaters': theaters, "seats": seats, 'error': error_message})
        return redirect('profile')
    return render(request, 'movies/seat_selection.html', {'theaters': theaters, "seats": seats})
