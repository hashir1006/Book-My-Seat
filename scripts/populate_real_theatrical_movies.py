import os, sys, uuid
from datetime import timedelta
from decimal import Decimal

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')

import django
django.setup()

from django.utils import timezone
from django.utils.text import slugify
from movies.models import Movie, Theater, Seat, Genre, Language, ensure_show_seats_exist

# 1. Setup All Genres
GENRES_DATA = [
    ('Action', 'action'),
    ('Adventure', 'adventure'),
    ('Animation', 'animation'),
    ('Biography', 'biography'),
    ('Comedy', 'comedy'),
    ('Crime', 'crime'),
    ('Drama', 'drama'),
    ('Epic', 'epic'),
    ('Family', 'family'),
    ('History', 'history'),
    ('Horror', 'horror'),
    ('Romance', 'romance'),
    ('Sci-Fi', 'sci-fi'),
    ('Sport', 'sport'),
    ('Thriller', 'thriller'),
]

genre_objs = {}
for gname, gslug in GENRES_DATA:
    g, _ = Genre.objects.get_or_create(name=gname, defaults={'slug': gslug})
    if not g.slug:
        g.slug = gslug
        g.save()
    genre_objs[gname] = g

# 2. Setup All Languages
LANGS_DATA = [
    ('Hindi', 'hi'),
    ('English', 'en'),
    ('Telugu', 'te'),
    ('Tamil', 'ta'),
    ('Kannada', 'kn'),
    ('Malayalam', 'ml'),
]

lang_objs = {}
for lname, lcode in LANGS_DATA:
    l, _ = Language.objects.get_or_create(name=lname, defaults={'code': lcode})
    lang_objs[lname] = l

# 3. Comprehensive Real Movie Catalog Data
MOVIES_CONFIG = [
    # ---- Overwrite Demo Movies (IDs 1, 2, 3, 4, 5) ----
    {
        'id': 1,
        'name': 'The Avengers',
        'slug': 'the-avengers',
        'synopsis': "Earth's mightiest heroes must come together and learn to fight as a team to stop the mischievous Loki and his alien army from enslaving humanity.",
        'description': "Nick Fury of S.H.I.E.L.D. brings together Iron Man, Captain America, the Hulk, Thor, Black Widow, and Hawkeye to battle Loki and his Chitauri army invading New York.",
        'cast': 'Robert Downey Jr., Chris Evans, Scarlett Johansson, Mark Ruffalo, Chris Hemsworth, Tom Hiddleston',
        'image': 'movies/635217f73e372771013edb4c-the-avengers-poster-marvel-movie-canvas1.jpg',
        'genres': ['Action', 'Adventure', 'Sci-Fi'],
        'languages': ['English', 'Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=eOrNdBpGMv8',
        'release_date': '2012-05-04',
        'duration_minutes': 143,
        'age_certification': 'UA',
        'rating': Decimal('4.8'),
        'average_rating': Decimal('4.80'),
        'rating_count': 1850,
    },
    {
        'id': 2,
        'name': 'Bhool Bhulaiyaa 3',
        'slug': 'bhool-bhulaiyaa-3',
        'synopsis': "Rooh Baba returns to venture into a sinister haunted royal mansion in Bengal, confronting the resurrected spirit of the terrifying Manjulika.",
        'description': "Directed by Anees Bazmee, Rooh Baba faces his ultimate supernatural test as the dark secret of a cursed palace unfurls with chilling horror and uproarious comedy.",
        'cast': 'Kartik Aaryan, Vidya Balan, Madhuri Dixit, Triptii Dimri, Rajpal Yadav, Sanjay Mishra',
        'image': 'movies/poster_bhool_bhulaiyaa_3.jpg',
        'genres': ['Comedy', 'Horror'],
        'languages': ['Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=5aK7Zeq_k9A',
        'release_date': '2024-11-01',
        'duration_minutes': 158,
        'age_certification': 'UA',
        'rating': Decimal('4.6'),
        'average_rating': Decimal('4.60'),
        'rating_count': 940,
    },
    {
        'id': 3,
        'name': '12th Fail',
        'slug': '12th-fail',
        'synopsis': "Based on the true story of IPS officer Manoj Kumar Sharma, who overcomes crushing poverty and academic failures to restart his life and conquer the UPSC exam.",
        'description': "A landmark biographical drama directed by Vidhu Vinod Chopra celebrating relentless integrity, resilience, and the power of love during the hardest pursuit of dreams.",
        'cast': 'Vikrant Massey, Medha Shankr, Anant V Joshi, Anshumaan Pushkar, Priyanshu Chatterjee',
        'image': 'movies/poster_12th_fail.jpg',
        'genres': ['Biography', 'Drama'],
        'languages': ['Hindi', 'Tamil', 'Telugu'],
        'trailer_url': 'https://www.youtube.com/watch?v=we5n5eA_rG0',
        'release_date': '2023-10-27',
        'duration_minutes': 147,
        'age_certification': 'U',
        'rating': Decimal('5.0'),
        'average_rating': Decimal('4.95'),
        'rating_count': 3200,
    },
    {
        'id': 4,
        'name': 'Devara: Part 1',
        'slug': 'devara-part-1',
        'synopsis': "An epic coastal saga of a fierce chieftain and his courageous lineage battling treacherous smugglers and ruthless rivals across the violent red seas.",
        'description': "High-voltage oceanic action spectacle directed by Koratala Siva featuring breathtaking stunt sequences, hard-hitting emotional drama, and a pulse-pounding soundtrack.",
        'cast': 'N.T. Rama Rao Jr., Janhvi Kapoor, Saif Ali Khan, Prakash Raj, Srikanth, Shine Tom Chacko',
        'image': 'movies/poster_devara.jpg',
        'genres': ['Action', 'Drama', 'Thriller'],
        'languages': ['Telugu', 'Hindi', 'Tamil', 'Kannada', 'Malayalam'],
        'trailer_url': 'https://www.youtube.com/watch?v=4rgUVp2vF1g',
        'release_date': '2024-09-27',
        'duration_minutes': 178,
        'age_certification': 'UA',
        'rating': Decimal('4.7'),
        'average_rating': Decimal('4.70'),
        'rating_count': 1620,
    },
    {
        'id': 5,
        'name': 'Inside Out 2',
        'slug': 'inside-out-2',
        'synopsis': "Riley enters her teenage years as Headquarters undergoes a sudden demolition to make room for unexpected new Emotions: Anxiety, Envy, Ennui, and Embarrassment.",
        'description': "Disney and Pixar's global record-breaking animation masterpiece exploring the emotional rollercoaster of adolescence with heartwarming humor and profound insight.",
        'cast': 'Amy Poehler, Maya Hawke, Kensington Tallman, Liza Lapira, Tony Hale, Lewis Black',
        'image': 'movies/poster_inside_out_2.jpg',
        'genres': ['Animation', 'Adventure', 'Comedy', 'Family'],
        'languages': ['English', 'Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=LEjhY15eCx0',
        'release_date': '2024-06-14',
        'duration_minutes': 96,
        'age_certification': 'U',
        'rating': Decimal('4.9'),
        'average_rating': Decimal('4.88'),
        'rating_count': 2400,
    },

    # ---- Additional Real Top Theatrical Blockbusters Across All Genres ----
    {
        'name': 'Deadpool & Wolverine',
        'slug': 'deadpool-and-wolverine',
        'synopsis': "Wolverine is recovering from past grief when he crosses paths with the loudmouth Wade Wilson to save their universe from total annihilation.",
        'description': "The ultimate Marvel team-up directed by Shawn Levy, packing R-rated multiversal action, razor-sharp meta humor, and iconic cameos.",
        'cast': 'Ryan Reynolds, Hugh Jackman, Emma Corrin, Matthew Macfadyen, Dafne Keen, Jon Favreau',
        'image': 'movies/poster_deadpool_wolverine.jpg',
        'genres': ['Action', 'Comedy', 'Sci-Fi'],
        'languages': ['English', 'Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=73_1biulkYk',
        'release_date': '2024-07-26',
        'duration_minutes': 128,
        'age_certification': 'A',
        'rating': Decimal('4.8'),
        'average_rating': Decimal('4.82'),
        'rating_count': 2750,
    },
    {
        'name': 'Shaitaan',
        'slug': 'shaitaan',
        'synopsis': "A family's tranquil farmhouse getaway turns into a horrific psychological nightmare when an uninvited sinister guest hypnotizes their teenage daughter.",
        'description': "Vikas Bahl's nail-biting supernatural psychological thriller pitting a desperate father's love against dark black-magic occult manipulation.",
        'cast': 'Ajay Devgn, R. Madhavan, Jyotika, Janki Bodiwala, Anngad Raaj',
        'image': 'movies/poster_shaitaan.jpg',
        'genres': ['Horror', 'Thriller'],
        'languages': ['Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=x_uL8F8Qc0w',
        'release_date': '2024-03-08',
        'duration_minutes': 132,
        'age_certification': 'UA',
        'rating': Decimal('4.5'),
        'average_rating': Decimal('4.52'),
        'rating_count': 1120,
    },
    {
        'name': 'Bad Newz',
        'slug': 'bad-newz',
        'synopsis': "A bizarre medical anomaly of heteropaternal superfecundation creates riotous rivalry between two men expecting twins with the same ambitious woman.",
        'description': "An upbeat comedy of errors directed by Anand Tiwari filled with chartbuster dance numbers, dynamic chemistry, and heartfelt modern relationship dilemmas.",
        'cast': 'Vicky Kaushal, Triptii Dimri, Ammy Virk, Neha Dhupia, Sheeba Chaddha',
        'image': 'movies/poster_bad_newz.jpg',
        'genres': ['Comedy', 'Romance'],
        'languages': ['Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=tcWfFh28YxU',
        'release_date': '2024-07-19',
        'duration_minutes': 142,
        'age_certification': 'UA',
        'rating': Decimal('4.3'),
        'average_rating': Decimal('4.30'),
        'rating_count': 830,
    },
    {
        'name': 'Article 370',
        'slug': 'article-370',
        'synopsis': "In the aftermath of the 2016 Kashmir unrest, an NIA field officer and the PMO secretary execute a covert political and security strategy to dismantle terrorism.",
        'description': "Tense, gripping geopolitical thriller directed by Aditya Suhas Jambhale detailing the covert operational intelligence behind one of India's historic constitutional decisions.",
        'cast': 'Yami Gautam, Priyamani, Arun Govil, Kiran Karmarkar, Raj Arjun',
        'image': 'movies/poster_article_370.jpg',
        'genres': ['Action', 'Drama', 'Thriller'],
        'languages': ['Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=6XxvN5kO_n4',
        'release_date': '2024-02-23',
        'duration_minutes': 160,
        'age_certification': 'UA',
        'rating': Decimal('4.8'),
        'average_rating': Decimal('4.78'),
        'rating_count': 1950,
    },
    {
        'name': 'Chandu Champion',
        'slug': 'chandu-champion',
        'synopsis': "The extraordinary true journey of Murlikant Petkar, who fought for India in the 1965 war, survived 9 bullets, and battled disability to win Olympic gold.",
        'description': "Kabir Khan directs Kartik Aaryan in an inspiring sports biographical triumph capturing the indomitable spirit of India's forgotten first Paralympic champion.",
        'cast': 'Kartik Aaryan, Vijay Raaz, Bhuvan Arora, Yashpal Sharma, Rajpal Yadav',
        'image': 'movies/poster_chandu_champion.jpg',
        'genres': ['Biography', 'Drama', 'Sport'],
        'languages': ['Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=d_kS_Z98n14',
        'release_date': '2024-06-14',
        'duration_minutes': 143,
        'age_certification': 'U',
        'rating': Decimal('4.7'),
        'average_rating': Decimal('4.72'),
        'rating_count': 1380,
    },
    {
        'name': 'Despicable Me 4',
        'slug': 'despicable-me-4',
        'synopsis': "Gru and Lucy welcome Gru Jr. to the family while confronting the revenge-seeking supervillain Maxime Le Mal and his glamorous femme fatale girlfriend.",
        'description': "The beloved Illumination animation franchise returns with Mega Minions, high-flying gadgets, slapstick hilarity, and wholesome family fun.",
        'cast': 'Steve Carell, Kristen Wiig, Will Ferrell, Sofia Vergara, Joey King, Stephen Colbert',
        'image': 'movies/poster_despicable_me_4.jpg',
        'genres': ['Animation', 'Adventure', 'Comedy', 'Family'],
        'languages': ['English', 'Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=qQlr9-rF32A',
        'release_date': '2024-07-03',
        'duration_minutes': 94,
        'age_certification': 'U',
        'rating': Decimal('4.6'),
        'average_rating': Decimal('4.60'),
        'rating_count': 1560,
    },
    {
        'name': 'The Greatest of All Time (GOAT)',
        'slug': 'the-greatest-of-all-time',
        'synopsis': "An elite field agent of the Special Anti-Terrorist Squad is forced out of retirement when an international syndicate unleashes a lethal clone from his past.",
        'description': "Thalapathy Vijay shines in a dual role in Venkat Prabhu's sci-fi espionage action thriller packed with edge-of-the-seat chase sequences and twists.",
        'cast': 'Vijay, Prashanth, Prabhu Deva, Mohan, Jayaram, Sneha, Meenakshi Chaudhary',
        'image': 'movies/poster_goat.jpg',
        'genres': ['Action', 'Sci-Fi', 'Thriller'],
        'languages': ['Tamil', 'Telugu', 'Hindi'],
        'trailer_url': 'https://www.youtube.com/watch?v=hxZ_5E9YqK0',
        'release_date': '2024-09-05',
        'duration_minutes': 179,
        'age_certification': 'UA',
        'rating': Decimal('4.6'),
        'average_rating': Decimal('4.62'),
        'rating_count': 2100,
    },
]

# 4. Standard Mumbai Theaters for Real Screenings
THEATERS_TEMPLATE = [
    {
        'name': 'PVR ICON: Gold Class & Laser (Infinity Mall, Versova)',
        'city': 'Mumbai',
        'hour_offset': 10,  # 10:00 AM
    },
    {
        'name': 'INOX: Megaplex IMAX (Inorbit Mall, Malad)',
        'city': 'Mumbai',
        'hour_offset': 13,  # 01:00 PM
    },
    {
        'name': 'PVR Maison Boutique (Jio World Drive, BKC)',
        'city': 'Mumbai',
        'hour_offset': 16,  # 04:00 PM
    },
    {
        'name': 'Cinépolis VIP 4DX (Viviana Mall, Thane)',
        'city': 'Mumbai',
        'hour_offset': 19,  # 07:00 PM
    },
]

now = timezone.now()
target_date = (now + timedelta(days=2)).replace(minute=0, second=0, microsecond=0)

created_or_updated = []

for conf in MOVIES_CONFIG:
    mid = conf.get('id')
    movie = None
    if mid:
        movie = Movie.objects.filter(id=mid).first()

    if not movie:
        movie = Movie.objects.filter(slug=conf['slug']).first()

    if not movie:
        movie = Movie(slug=conf['slug'])

    movie.name = conf['name']
    movie.slug = conf['slug']
    movie.synopsis = conf['synopsis']
    movie.description = conf['description']
    movie.cast = conf['cast']
    movie.image = conf['image']
    movie.trailer_url = conf['trailer_url']
    movie.release_date = conf['release_date']
    movie.duration_minutes = conf['duration_minutes']
    movie.age_certification = conf['age_certification']
    movie.rating = conf['rating']
    movie.average_rating = conf['average_rating']
    movie.rating_count = conf['rating_count']
    movie.is_published = True
    movie.save()

    # Set genres & languages
    m_genres = [genre_objs[g] for g in conf['genres'] if g in genre_objs]
    movie.genres.set(m_genres)

    m_langs = [lang_objs[l] for l in conf['languages'] if l in lang_objs]
    movie.languages.set(m_langs)

    # Ensure showtimes across Mumbai theaters
    for t_spec in THEATERS_TEMPLATE:
        showtime = target_date.replace(hour=t_spec['hour_offset'])
        theater, _ = Theater.objects.get_or_create(
            movie=movie,
            name=t_spec['name'],
            defaults={'city': t_spec['city'], 'time': showtime}
        )
        theater.time = showtime
        theater.city = t_spec['city']
        theater.save()

        # Guarantee seats exist for this auditorium
        ensure_show_seats_exist(theater)

    created_or_updated.append(movie.name)

# Also update existing blockbusters' showtimes to future active dates
EXISTING_BLOCKBUSTERS = [
    'Stree 2: Sarkate Ka Aatank',
    'Kalki 2898 AD',
    'Dune: Part Two',
    'Fighter',
    'Animal',
    'Jawan',
    'Oppenheimer',
    'Avengers: Endgame',
    'Interstellar'
]

for title in EXISTING_BLOCKBUSTERS:
    m = Movie.objects.filter(name=title).first()
    if m:
        for t_spec in THEATERS_TEMPLATE:
            showtime = target_date.replace(hour=t_spec['hour_offset'])
            theater, _ = Theater.objects.get_or_create(
                movie=m,
                name=t_spec['name'],
                defaults={'city': t_spec['city'], 'time': showtime}
            )
            theater.time = showtime
            theater.city = t_spec['city']
            theater.save()
            ensure_show_seats_exist(theater)

print(f"Successfully populated and refreshed {len(created_or_updated)} real theatrical movies!")
