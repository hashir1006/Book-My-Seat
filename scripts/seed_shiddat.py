import os
import sys
from datetime import datetime, time as dtime, timedelta
from decimal import Decimal

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')

import django
django.setup()

from django.utils import timezone
from movies.models import Movie, Theater, Genre, Language, CastMember, ensure_show_seats_exist
from movies.views import AUTHENTIC_CITY_VENUES

def main():
    print("Seeding movie: Shiddat...")

    # 1. Genres
    romance_genre, _ = Genre.objects.get_or_create(name='Romance', defaults={'slug': 'romance'})
    drama_genre, _ = Genre.objects.get_or_create(name='Drama', defaults={'slug': 'drama'})

    # 2. Languages
    hindi_lang, _ = Language.objects.get_or_create(name='Hindi', defaults={'code': 'hi'})

    # 3. Cast & Crew
    cast_data = [
        ('Sunny Kaushal', 'Lead Actor', "Joginder 'Jaggi' Dhillon"),
        ('Radhika Madan', 'Lead Actress', 'Kartika Singh'),
        ('Mohit Raina', 'Supporting Actor', 'Gautam Miranda'),
        ('Diana Penty', 'Supporting Actress', 'Ira Sharma Miranda'),
        ('Kunal Deshmukh', 'Director', ''),
    ]
    cast_objs = []
    for c_name, c_role, c_char in cast_data:
        cm, _ = CastMember.objects.get_or_create(
            name=c_name,
            defaults={'role': c_role, 'character_name': c_char}
        )
        if c_role and cm.role != c_role:
            cm.role = c_role
            cm.save()
        cast_objs.append(cm)

    # 4. Movie Record
    movie, created = Movie.objects.get_or_create(
        slug='shiddat',
        defaults={
            'name': 'Shiddat',
            'original_title': 'Shiddat: Journey Beyond Love',
            'synopsis': "A passionate love story about Jaggi, a fiercely romantic young man who falls intensely in love with Kartika and embarks on an arduous, impossible journey from Punjab across continents to London to be reunited with her.",
            'description': "Directed by Kunal Deshmukh and starring Sunny Kaushal, Radhika Madan, Mohit Raina, and Diana Penty, Shiddat portrays the sheer power of unwavering belief in true love. When Jaggi meets Kartika at an all-India sports camp, their fiery bond sparks an unforgettable romance. Defying geographical boundaries, visa restrictions, and harrowing trials, Jaggi takes a perilous journey to London before Kartika gets married.",
            'cast': 'Sunny Kaushal, Radhika Madan, Mohit Raina, Diana Penty',
            'image': 'movies/poster_shiddat.jpg',
            'banner_image': 'movies/banner_shiddat.jpg',
            'trailer_url': 'https://www.youtube.com/watch?v=vSIdhL_IQIU',
            'trailer_title': 'Shiddat - Official Trailer | Sunny Kaushal, Radhika Madan, Mohit Raina, Diana Penty',
            'is_trailer_enabled': True,
            'release_date': '2021-10-01',
            'duration_minutes': 146,
            'age_certification': 'UA',
            'rating': Decimal('4.5'),
            'average_rating': Decimal('4.50'),
            'rating_count': 850,
            'primary_language': hindi_lang,
            'movie_format': '2D',
            'audio_format': 'Dolby Atmos',
            'country_of_origin': 'India',
            'status': 'Released',
            'is_published': True,
            'is_promotional_banner': True,
            'banner_title': 'Shiddat: Journey Beyond Love',
            'banner_subtitle': 'Feel the power of eternal love. Starring Sunny Kaushal & Radhika Madan.',
            'banner_cta_text': 'Book Tickets',
            'banner_priority': 10,
        }
    )

    if not created:
        movie.name = 'Shiddat'
        movie.original_title = 'Shiddat: Journey Beyond Love'
        movie.synopsis = "A passionate love story about Jaggi, a fiercely romantic young man who falls intensely in love with Kartika and embarks on an arduous, impossible journey from Punjab across continents to London to be reunited with her."
        movie.description = "Directed by Kunal Deshmukh and starring Sunny Kaushal, Radhika Madan, Mohit Raina, and Diana Penty, Shiddat portrays the sheer power of unwavering belief in true love. When Jaggi meets Kartika at an all-India sports camp, their fiery bond sparks an unforgettable romance. Defying geographical boundaries, visa restrictions, and harrowing trials, Jaggi takes a perilous journey to London before Kartika gets married."
        movie.cast = 'Sunny Kaushal, Radhika Madan, Mohit Raina, Diana Penty'
        movie.image = 'movies/poster_shiddat.jpg'
        movie.banner_image = 'movies/banner_shiddat.jpg'
        movie.trailer_url = 'https://www.youtube.com/watch?v=vSIdhL_IQIU'
        movie.trailer_title = 'Shiddat - Official Trailer | Sunny Kaushal, Radhika Madan, Mohit Raina, Diana Penty'
        movie.is_trailer_enabled = True
        movie.release_date = '2021-10-01'
        movie.duration_minutes = 146
        movie.age_certification = 'UA'
        movie.rating = Decimal('4.5')
        movie.average_rating = Decimal('4.50')
        movie.rating_count = 850
        movie.primary_language = hindi_lang
        movie.movie_format = '2D'
        movie.audio_format = 'Dolby Atmos'
        movie.country_of_origin = 'India'
        movie.status = 'Released'
        movie.is_published = True
        movie.is_promotional_banner = True
        movie.banner_title = 'Shiddat: Journey Beyond Love'
        movie.banner_subtitle = 'Feel the power of eternal love. Starring Sunny Kaushal & Radhika Madan.'
        movie.banner_cta_text = 'Book Tickets'
        movie.banner_priority = 10
        movie.save()

    movie.genres.set([romance_genre, drama_genre])
    movie.languages.set([hindi_lang])
    movie.cast_members.set(cast_objs)
    print(f"Movie saved: {movie.name} (ID: {movie.id}, Slug: {movie.slug})")

    # 5. Create Showtimes and Seats for Mumbai and other key cities for next 7 days
    today = timezone.localdate()
    tz = timezone.get_current_timezone()
    show_slots = [dtime(10, 0), dtime(13, 30), dtime(16, 45), dtime(19, 45)]

    theaters_created = 0
    seats_created = 0

    cities_to_seed = ['Mumbai', 'Delhi-NCR', 'Bengaluru', 'Pune']
    for city in cities_to_seed:
        venues = AUTHENTIC_CITY_VENUES.get(city, [])
        for day_offset in range(7):
            target_date = today + timedelta(days=day_offset)
            for venue_name, area in venues:
                for slot in show_slots:
                    show_dt = timezone.make_aware(datetime.combine(target_date, slot), tz)
                    theater, t_created = Theater.objects.get_or_create(
                        movie=movie,
                        name=venue_name,
                        time=show_dt,
                        defaults={'city': city, 'area': area}
                    )
                    if t_created:
                        theaters_created += 1
                        ensure_show_seats_exist(theater)

    print(f"Seeding completed. Created {theaters_created} new theater showtimes for Shiddat with authentic seating layouts.")

if __name__ == '__main__':
    main()
