import os
import django
from datetime import datetime, time, timedelta
from decimal import Decimal

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')
django.setup()

from django.utils import timezone
from movies.models import Movie, Theater, Venue, Genre, Language, CastMember, Seat, ShowSeat

def seed_habitat_and_shows():
    print("Starting Habitat & Stand-up Comedians Seeding...")
    
    # 1. Genres
    standup_genre, _ = Genre.objects.get_or_create(slug='stand-up-comedy', defaults={'name': 'Stand-up Comedy'})
    comedy_genre = Genre.objects.filter(slug='comedy').first() or Genre.objects.get_or_create(slug='comedy', defaults={'name': 'Comedy'})[0]
    live_genre, _ = Genre.objects.get_or_create(slug='live-show', defaults={'name': 'Live Show'})
    
    # 2. Languages
    hindi = Language.objects.filter(name='Hindi').first()
    english = Language.objects.filter(name='English').first()
    
    # 3. The Habitat Venue
    habitat_venue, created_v = Venue.objects.get_or_create(
        name="The Habitat: Comedy and Music Cafe",
        city="Mumbai",
        defaults={
            'address': "1st Floor, Hotel Unicontinental, 3rd Road, Khar West",
            'area': "Khar West",
            'state': "Maharashtra",
            'postal_code': "400052",
            'website': "https://indiehabitat.in",
            'is_active': True,
        }
    )
    if not created_v:
        habitat_venue.address = "1st Floor, Hotel Unicontinental, 3rd Road, Khar West"
        habitat_venue.area = "Khar West"
        habitat_venue.is_active = True
        habitat_venue.save()
    print(f"[OK] Venue configured: {habitat_venue.name} ({habitat_venue.city})")

    # 4. Comedians Data
    comedians_data = [
        {
            'key': 'samay',
            'name': 'Samay Raina',
            'role': 'Comedian / Performer',
            'bio': 'Stand-up comedian, YouTuber, and pioneer of online chess streaming entertainment in India. Known for dark comedy, sharp improv, and unfiltered crowd work.',
            'avatar': 'cast/cast_samay.jpg',
            'title': 'Samay Raina: Unfiltered Live',
            'synopsis': 'The king of dark humor and unfiltered crowd banter, Samay Raina performs his brand-new live special at The Habitat Khar.',
            'description': 'The Habitat presents Samay Raina live! Known for his sharp wit, viral YouTube chess streams, and bold crowd interaction, Samay brings an hour of fresh, punchy, uninhibited stand-up comedy to Mumbai’s most beloved intimate comedy room.',
            'poster': 'movies/poster_show_samay.jpg',
            'banner': 'movies/banner_show_samay.jpg',
            'duration': 75,
            'rating': Decimal('4.9'),
            'price_vip': Decimal('799.00'),
            'price_prime': Decimal('599.00'),
            'price_regular': Decimal('399.00'),
        },
        {
            'key': 'munawar',
            'name': 'Munawar Faruqui',
            'role': 'Comedian / Performer',
            'bio': 'Acclaimed stand-up comedian, rapper, and winner of Lock Upp and Bigg Boss 17. Famous for poignant storytelling, satirical wordplay, and heartfelt comedy.',
            'avatar': 'cast/cast_munawar.jpg',
            'title': 'Munawar Faruqui: Dhandho Live',
            'synopsis': 'Winner of Bigg Boss 17, Munawar Faruqui brings his soul-stirring storytelling and razor-sharp satire live to The Habitat Mumbai.',
            'description': 'Catch Munawar Faruqui performing live in an exclusive, intimate setting at The Habitat. Dhandho Live combines hilarious observational jokes, poetic couplets, and personal revelations in a performance that will keep you laughing and thinking.',
            'poster': 'movies/poster_show_munawar.jpg',
            'banner': 'movies/banner_show_munawar.jpg',
            'duration': 80,
            'rating': Decimal('4.8'),
            'price_vip': Decimal('899.00'),
            'price_prime': Decimal('699.00'),
            'price_regular': Decimal('499.00'),
        },
        {
            'key': 'kamra',
            'name': 'Kunal Kamra',
            'role': 'Comedian / Performer',
            'bio': 'Fearless political and social satirist, podcaster, and one of India’s most influential observational comics.',
            'avatar': 'cast/cast_kamra.jpg',
            'title': 'Kunal Kamra: Fresh Material Live',
            'synopsis': 'Fearless, topical, and punchy. Kunal Kamra tests brand-new material examining politics, media, and everyday absurdities at The Habitat.',
            'description': 'Kunal Kamra returns to his home ground at The Habitat Khar to test brand-new hour material. An evening of incisive wit, biting satire, and razor-sharp observations on modern society and current affairs.',
            'poster': 'movies/poster_show_kamra.jpg',
            'banner': 'movies/banner_show_kamra.jpg',
            'duration': 75,
            'rating': Decimal('4.7'),
            'price_vip': Decimal('799.00'),
            'price_prime': Decimal('599.00'),
            'price_regular': Decimal('399.00'),
        },
        {
            'key': 'abhishek',
            'name': 'Abhishek Upmanyu',
            'role': 'Comedian / Performer',
            'bio': 'One of the most beloved stand-up comedians in India, known for hit specials "Thoda Saaf Bol" and "Jealous of Sabziwala" with over 4 million YouTube subscribers.',
            'avatar': 'cast/cast_abhishek.jpg',
            'title': 'Abhishek Upmanyu: Toxic Live',
            'synopsis': 'Celebrated observational comedy icon Abhishek Upmanyu returns with hilarious stories about overthinking, health, and relationship dilemmas.',
            'description': 'Abhishek Upmanyu takes the mic at The Habitat Khar for a brand new edition of "Toxic". Rapid-fire delivery, absurd logic, relatable angst, and non-stop punchlines make this a must-watch comedy event.',
            'poster': 'movies/poster_show_abhishek.jpg',
            'banner': 'movies/banner_show_abhishek.jpg',
            'duration': 85,
            'rating': Decimal('4.9'),
            'price_vip': Decimal('899.00'),
            'price_prime': Decimal('699.00'),
            'price_regular': Decimal('499.00'),
        },
        {
            'key': 'zakir',
            'name': 'Zakir Khan',
            'role': 'Comedian / Storyteller',
            'bio': 'India’s most celebrated comedic storyteller and creator of Haq Se Single, Kaksha Gyarvi, and Tathastu. The undisputed king of heartwarming humor.',
            'avatar': 'cast/cast_zakir.jpg',
            'title': 'Zakir Khan: Live at The Habitat',
            'synopsis': 'The Sakht Launda himself presents intimate storytelling, poetic punchlines, and heartwarming camaraderie live at The Habitat.',
            'description': 'Experience the magic of Zakir Khan up close in the intimate 80-seat club setting of The Habitat. Unfiltered anecdotes of friendships, family, romance, and growing up that resonate with every Indian heart.',
            'poster': 'movies/poster_show_zakir.jpg',
            'banner': 'movies/banner_show_zakir.jpg',
            'duration': 90,
            'rating': Decimal('5.0'),
            'price_vip': Decimal('999.00'),
            'price_prime': Decimal('799.00'),
            'price_regular': Decimal('599.00'),
        },
        {
            'key': 'bassi',
            'name': 'Anubhav Singh Bassi',
            'role': 'Comedian / Storyteller',
            'bio': 'Stand-up comedian and lawyer turned entertainer known for blockbuster specials "Bas Kar Bassi" and "Kisi Ko Batana Mat".',
            'avatar': 'cast/cast_bassi.jpg',
            'title': 'Anubhav Singh Bassi: Kisi Ko Batana Mat',
            'synopsis': 'Bassi recounts hilarious misadventures from college days, hostel stories, and courtroom blunders in his signature conversational style.',
            'description': 'Bassi is back live at The Habitat Khar! Sit back and enjoy his trademark long-form storytelling about hostel roommates, law entrance mishaps, and hilarious encounters with authority.',
            'poster': 'movies/poster_show_bassi.jpg',
            'banner': 'movies/banner_show_bassi.jpg',
            'duration': 85,
            'rating': Decimal('4.8'),
            'price_vip': Decimal('899.00'),
            'price_prime': Decimal('699.00'),
            'price_regular': Decimal('499.00'),
        },
        {
            'key': 'harsh',
            'name': 'Harsh Gujral',
            'role': 'Comedian / Performer',
            'bio': 'High-octane crowd puller known for spontaneous roasts, typical North Indian humor, and punchy timing with millions of YouTube views.',
            'avatar': 'cast/cast_harsh.jpg',
            'title': 'Harsh Gujral: Jo Bolta Hai Wohi Hota Hai',
            'synopsis': 'High-octane punchlines, fearless crowd roasts, and typical North Indian humor in a packed, energetic session at The Habitat Khar.',
            'description': 'Be prepared to be in the line of fire! Harsh Gujral’s live show at The Habitat is renowned for rapid-fire crowd interactions, brutal roast humor, and infectious energy that will have you laughing till your jaws hurt.',
            'poster': 'movies/poster_show_harsh.jpg',
            'banner': 'movies/banner_show_harsh.jpg',
            'duration': 75,
            'rating': Decimal('4.7'),
            'price_vip': Decimal('799.00'),
            'price_prime': Decimal('599.00'),
            'price_regular': Decimal('399.00'),
        }
    ]

    now = timezone.now()
    today = timezone.localdate()

    for item in comedians_data:
        # Cast Member
        cast_obj, _ = CastMember.objects.get_or_create(
            name=item['name'],
            defaults={
                'role': item['role'],
                'department': 'Cast',
                'bio': item['bio'],
                'avatar': item['avatar']
            }
        )
        cast_obj.avatar = item['avatar']
        cast_obj.bio = item['bio']
        cast_obj.save()

        # Movie (Live Stand-up Comedy Show)
        movie_obj, m_created = Movie.objects.get_or_create(
            name=item['title'],
            defaults={
                'synopsis': item['synopsis'],
                'description': item['description'],
                'image': item['poster'],
                'banner_image': item['banner'],
                'duration_minutes': item['duration'],
                'release_date': today,
                'status': Movie.STATUS_NOW_SHOWING,
                'is_published': True,
                'primary_language': hindi,
                'movie_format': 'LIVE_COMEDY',
                'age_certification': 'UA',
                'rating': item['rating'],
                'average_rating': item['rating'],
                'rating_count': 120,
            }
        )
        movie_obj.synopsis = item['synopsis']
        movie_obj.description = item['description']
        movie_obj.image = item['poster']
        movie_obj.banner_image = item['banner']
        movie_obj.status = Movie.STATUS_NOW_SHOWING
        movie_obj.is_published = True
        movie_obj.movie_format = 'LIVE_COMEDY'
        movie_obj.save()

        movie_obj.genres.add(standup_genre, comedy_genre, live_genre)
        movie_obj.languages.add(hindi, english)
        movie_obj.cast_members.add(cast_obj)

        print(f"[OK] Show record: {movie_obj.name} (ID: {movie_obj.id})")

        # Create The Habitat Screenings for next 7 days
        # Times: 6:00 PM and 8:30 PM (and 10:15 PM on weekend)
        for day_offset in range(7):
            show_date = today + timedelta(days=day_offset)
            show_times = [time(18, 0), time(20, 30)]
            if show_date.weekday() in [4, 5, 6]:  # Fri, Sat, Sun
                show_times.append(time(22, 15))

            for st in show_times:
                dt = timezone.make_aware(datetime.combine(show_date, st))
                theater_name = "The Habitat: Main Stage (Khar West)"
                
                theater_obj, t_created = Theater.objects.get_or_create(
                    name=theater_name,
                    movie=movie_obj,
                    time=dt,
                    defaults={
                        'city': 'Mumbai',
                        'area': 'Khar West',
                        'state': 'Maharashtra',
                        'venue': habitat_venue,
                        'is_active': True,
                    }
                )
                if not t_created and not theater_obj.venue:
                    theater_obj.venue = habitat_venue
                    theater_obj.save(update_fields=['venue'])

                # Initialize Habitat Seating Grid (Rows A-F, 10 seats each = 60 seats)
                # Row A, B: VIP Front (Stage-front view)
                # Row C, D: Premium Center
                # Row E, F: General Seating
                seats = list(theater_obj.seats.all())
                if not seats:
                    row_configs = [('A', 8), ('B', 8), ('C', 10), ('D', 10), ('E', 10), ('F', 10)]
                    new_seats = []
                    for row_letter, count in row_configs:
                        for num in range(1, count + 1):
                            cat = 'VIP' if row_letter in ['A', 'B'] else ('PREMIUM' if row_letter in ['C', 'D'] else 'REGULAR')
                            new_seats.append(Seat(
                                theater=theater_obj,
                                seat_number=f"{row_letter}{num}",
                                row_label=row_letter,
                                seat_category=cat,
                                is_booked=False
                            ))
                    Seat.objects.bulk_create(new_seats)
                    seats = list(theater_obj.seats.all())

                # ShowSeats with tiered pricing
                existing_ss_ids = set(theater_obj.show_seats.values_list('seat_id', flat=True))
                missing_seats = [s for s in seats if s.id not in existing_ss_ids]
                if missing_seats:
                    new_show_seats = []
                    for s in missing_seats:
                        row = s.seat_number[0].upper()
                        if row in ['A', 'B']:
                            p = item['price_vip']
                        elif row in ['C', 'D']:
                            p = item['price_prime']
                        else:
                            p = item['price_regular']
                        new_show_seats.append(ShowSeat(
                            theater=theater_obj,
                            seat=s,
                            status=ShowSeat.STATUS_AVAILABLE,
                            price=p
                        ))
                    ShowSeat.objects.bulk_create(new_show_seats)

    print("\n[SUCCESS] Habitat venue, 7 comedian shows, and daily intimate screenings seeded successfully!")

if __name__ == '__main__':
    seed_habitat_and_shows()
