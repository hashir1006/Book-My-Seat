import os
import sys
import json
import random
import urllib.request
import urllib.parse
from datetime import timedelta
from django.utils import timezone

# Setup Django environment
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')
import django
django.setup()

from django.core.files.base import ContentFile
from movies.models import (
    Movie, Theater, Seat, ShowSeat, Genre, Language, CastMember, ensure_show_seats_exist
)

USER_AGENT = 'BookMySeatApp/2.0 (contact@bookmyseat.local; pairs@cinemadb.org)'

def fetch_wiki_image_url(page_title):
    api_url = f"https://en.wikipedia.org/w/api.php?action=query&titles={urllib.parse.quote(page_title)}&prop=pageimages&format=json&pithumbsize=600"
    req = urllib.request.Request(api_url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            for pid, info in data.get('query', {}).get('pages', {}).items():
                thumb = info.get('thumbnail', {}).get('source')
                if thumb:
                    return thumb
    except Exception as e:
        print(f"  [!] Failed wiki lookup for {page_title}: {e}")
    return None

def fetch_wiki_file_url(filename):
    api_url = f"https://en.wikipedia.org/w/api.php?action=query&titles=File:{urllib.parse.quote(filename)}&prop=imageinfo&iiprop=url&format=json"
    req = urllib.request.Request(api_url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            for pid, info in data.get('query', {}).get('pages', {}).items():
                imginfo = info.get('imageinfo', [])
                if imginfo:
                    return imginfo[0].get('url')
    except Exception as e:
        print(f"  [!] Failed wiki file lookup for {filename}: {e}")
    return None

def download_image_bytes(url):
    if not url:
        return None
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return resp.read()
    except Exception as e:
        print(f"  [!] Image download failed from {url[:60]}...: {e}")
        return None

def create_svg_avatar(name, bg_color="#1E2538", text_color="#FF244F"):
    initials = "".join([part[0].upper() for part in name.split()[:2]]) or "CB"
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">
        <rect width="100%" height="100%" fill="{bg_color}"/>
        <circle cx="150" cy="150" r="130" fill="none" stroke="{text_color}" stroke-width="6" opacity="0.4"/>
        <text x="50%" y="54%" font-family="Arial, Helvetica, sans-serif" font-size="90" font-weight="bold" fill="{text_color}" text-anchor="middle" dominant-baseline="middle">{initials}</text>
    </svg>'''
    return svg.encode('utf-8')

# Master Movies Catalog with Authentic Details
MOVIES_DATA = [
    {
        "name": "Kalki 2898 AD",
        "wiki_file": "Kalki_2898_AD.jpg",
        "rating": 4.8,
        "genres": ["Action", "Sci-Fi", "Adventure"],
        "languages": ["Hindi", "Telugu", "Tamil"],
        "duration_minutes": 181,
        "age_certification": "UA",
        "release_date": "2024-06-27",
        "trailer_url": "https://www.youtube.com/watch?v=kQDd1AhGIHk",
        "description": "Set in a post-apocalyptic world in 2898 AD, Bhairava, a bounty hunter, sets out to capture SUM-80, a pregnant subject from the Complex ruled by Supreme Yaskin, leading to an epic battle guarded by the immortal warrior Ashwatthama.",
        "cast": [
            {"name": "Prabhas", "role": "Bhairava (Bounty Hunter)", "wiki_title": "Prabhas"},
            {"name": "Amitabh Bachchan", "role": "Ashwatthama (Immortal Guardian)", "wiki_title": "Amitabh Bachchan"},
            {"name": "Deepika Padukone", "role": "SUM-80 / Sumathi", "wiki_title": "Deepika Padukone"},
            {"name": "Kamal Haasan", "role": "Supreme Yaskin (Complex Ruler)", "wiki_title": "Kamal Haasan"},
            {"name": "Disha Patani", "role": "Roxie (Rebel Ally)", "wiki_title": "Disha Patani"},
            {"name": "Nag Ashwin", "role": "Director & Writer", "wiki_title": "Nag Ashwin"},
            {"name": "Santhosh Narayanan", "role": "Music Composer", "wiki_title": "Santhosh Narayanan"}
        ]
    },
    {
        "name": "Stree 2: Sarkate Ka Aatank",
        "wiki_file": "Stree_2.jpg",
        "rating": 4.7,
        "genres": ["Comedy", "Horror"],
        "languages": ["Hindi"],
        "duration_minutes": 147,
        "age_certification": "UA",
        "release_date": "2024-08-15",
        "trailer_url": "https://www.youtube.com/watch?v=VlvOgk5BHS4",
        "description": "The town of Chanderi is haunted once again by a headless demonic entity named 'Sarkata' who kidnaps progressive women. Vicky and his friends, along with the mysterious unnamed woman, must summon the spirit of Stree to save the town.",
        "cast": [
            {"name": "Rajkummar Rao", "role": "Vicky (The Tailor Hero)", "wiki_title": "Rajkummar Rao"},
            {"name": "Shraddha Kapoor", "role": "The Mystery Woman", "wiki_title": "Shraddha Kapoor"},
            {"name": "Pankaj Tripathi", "role": "Rudra Bhaiya (Paranormal Expert)", "wiki_title": "Pankaj Tripathi"},
            {"name": "Abhishek Banerjee", "role": "Jana (Possessed Ally)", "wiki_title": "Abhishek Banerjee"},
            {"name": "Aparshakti Khurana", "role": "Bittu", "wiki_title": "Aparshakti Khurana"},
            {"name": "Amar Kaushik", "role": "Director", "wiki_title": "Amar Kaushik"},
            {"name": "Sachin-Jigar", "role": "Music Directors", "wiki_title": "Sachin–Jigar"}
        ]
    },
    {
        "name": "Jawan",
        "wiki_file": "Jawan_film_poster.jpg",
        "rating": 4.9,
        "genres": ["Action", "Thriller", "Drama"],
        "languages": ["Hindi", "Tamil", "Telugu"],
        "duration_minutes": 169,
        "age_certification": "UA",
        "release_date": "2023-09-07",
        "trailer_url": "https://www.youtube.com/watch?v=COv52Qyctws",
        "description": "A high-octane emotional action thriller that outlines the journey of a man driven by a personal vendetta to right the wrongs in society, while keeping a promise made years ago, facing off against an unscrupulous arms dealer.",
        "cast": [
            {"name": "Shah Rukh Khan", "role": "Vikram Rathore & Captain Azad", "wiki_title": "Shah Rukh Khan"},
            {"name": "Nayanthara", "role": "Narmada Rai (Special Officer)", "wiki_title": "Nayanthara"},
            {"name": "Vijay Sethupathi", "role": "Kaalie Gaikwad (Arms Dealer)", "wiki_title": "Vijay Sethupathi"},
            {"name": "Deepika Padukone", "role": "Aishwarya Rathore", "wiki_title": "Deepika Padukone"},
            {"name": "Priyamani", "role": "Lakshmi (Squad Commando)", "wiki_title": "Priyamani"},
            {"name": "Atlee", "role": "Director & Writer", "wiki_title": "Atlee (director)"},
            {"name": "Anirudh Ravichander", "role": "Music Composer", "wiki_title": "Anirudh Ravichander"}
        ]
    },
    {
        "name": "Dune: Part Two",
        "wiki_file": "Dune_Part_Two_poster.jpeg",
        "rating": 4.9,
        "genres": ["Sci-Fi", "Adventure", "Epic"],
        "languages": ["English", "Hindi"],
        "duration_minutes": 166,
        "age_certification": "UA",
        "release_date": "2024-03-01",
        "trailer_url": "https://www.youtube.com/watch?v=Way9Dexny3w",
        "description": "Paul Atreides unites with Chani and the Fremen while seeking revenge against the conspirators who destroyed his family. Facing a choice between the love of his life and the fate of the universe, he endeavors to prevent a terrible future.",
        "cast": [
            {"name": "Timothée Chalamet", "role": "Paul Atreides (Muad'Dib)", "wiki_title": "Timothée Chalamet"},
            {"name": "Zendaya", "role": "Chani (Fremen Warrior)", "wiki_title": "Zendaya"},
            {"name": "Rebecca Ferguson", "role": "Lady Jessica (Bene Gesserit)", "wiki_title": "Rebecca Ferguson"},
            {"name": "Javier Bardem", "role": "Stilgar (Fremen Leader)", "wiki_title": "Javier Bardem"},
            {"name": "Austin Butler", "role": "Feyd-Rautha Harkonnen", "wiki_title": "Austin Butler"},
            {"name": "Denis Villeneuve", "role": "Director & Producer", "wiki_title": "Denis Villeneuve"},
            {"name": "Hans Zimmer", "role": "Original Score Composer", "wiki_title": "Hans Zimmer"}
        ]
    },
    {
        "name": "Oppenheimer",
        "wiki_file": "Oppenheimer_(film).jpg",
        "rating": 4.9,
        "genres": ["Biography", "Drama", "History"],
        "languages": ["English", "Hindi"],
        "duration_minutes": 180,
        "age_certification": "A",
        "release_date": "2023-07-21",
        "trailer_url": "https://www.youtube.com/watch?v=uYPbbksJxIg",
        "description": "The story of American scientist J. Robert Oppenheimer and his role in the development of the atomic bomb during the Manhattan Project, exploring the moral and political fallout of ushering in the nuclear age.",
        "cast": [
            {"name": "Cillian Murphy", "role": "J. Robert Oppenheimer", "wiki_title": "Cillian Murphy"},
            {"name": "Emily Blunt", "role": "Katherine 'Kitty' Oppenheimer", "wiki_title": "Emily Blunt"},
            {"name": "Matt Damon", "role": "General Leslie Groves", "wiki_title": "Matt Damon"},
            {"name": "Robert Downey Jr.", "role": "Lewis Strauss (AEC Chairman)", "wiki_title": "Robert Downey Jr."},
            {"name": "Florence Pugh", "role": "Jean Tatlock", "wiki_title": "Florence Pugh"},
            {"name": "Christopher Nolan", "role": "Director & Screenwriter", "wiki_title": "Christopher Nolan"},
            {"name": "Ludwig Göransson", "role": "Music Composer", "wiki_title": "Ludwig Göransson"}
        ]
    },
    {
        "name": "Animal",
        "wiki_file": "Animal_(2023_film)_poster.jpg",
        "rating": 4.6,
        "genres": ["Action", "Crime", "Drama"],
        "languages": ["Hindi", "Telugu", "Tamil"],
        "duration_minutes": 201,
        "age_certification": "A",
        "release_date": "2023-12-01",
        "trailer_url": "https://www.youtube.com/watch?v=sk8xDh3Tlt0",
        "description": "A son's obsessive love for his distant father drives him into a ruthless, violent path of vengeance and underworld warfare after an assassination attempt threatens his father's industrial empire.",
        "cast": [
            {"name": "Ranbir Kapoor", "role": "Ranvijay Singh & Aziz Haque", "wiki_title": "Ranbir Kapoor"},
            {"name": "Rashmika Mandanna", "role": "Geetanjali Singh", "wiki_title": "Rashmika Mandanna"},
            {"name": "Anil Kapoor", "role": "Balbir Singh (Steel Tycoon)", "wiki_title": "Anil Kapoor"},
            {"name": "Bobby Deol", "role": "Abrar Haque (Underworld Nemesis)", "wiki_title": "Bobby Deol"},
            {"name": "Triptii Dimri", "role": "Zoya", "wiki_title": "Triptii Dimri"},
            {"name": "Sandeep Reddy Vanga", "role": "Director & Editor", "wiki_title": "Sandeep Reddy Vanga"},
            {"name": "Harshavardhan Rameshwar", "role": "Music Director", "wiki_title": "Harshavardhan Rameshwar"}
        ]
    },
    {
        "name": "Fighter",
        "wiki_file": "Fighter film teaser.jpg",
        "rating": 4.7,
        "genres": ["Action", "Thriller"],
        "languages": ["Hindi"],
        "duration_minutes": 166,
        "age_certification": "UA",
        "release_date": "2024-01-25",
        "trailer_url": "https://www.youtube.com/watch?v=6amIq_mP4xM",
        "description": "An elite squadron of the Indian Air Force, the Air Dragons, is assembled to counter sudden terrorist threats. The pilots face life-or-death missions, internal camaraderie, and patriotic sacrifices.",
        "cast": [
            {"name": "Hrithik Roshan", "role": "Squadron Leader Shamsher 'Patty' Pathania", "wiki_title": "Hrithik Roshan"},
            {"name": "Deepika Padukone", "role": "Squadron Leader Minal 'Minni' Rathore", "wiki_title": "Deepika Padukone"},
            {"name": "Anil Kapoor", "role": "Group Captain Rakesh 'Rocky' Jai Singh", "wiki_title": "Anil Kapoor"},
            {"name": "Karan Singh Grover", "role": "Squadron Leader Sartaj 'Taj' Gill", "wiki_title": "Karan Singh Grover"},
            {"name": "Akshay Oberoi", "role": "Squadron Leader Basheer 'Bash' Khan", "wiki_title": "Akshay Oberoi"},
            {"name": "Siddharth Anand", "role": "Director & Screenplay", "wiki_title": "Siddharth Anand"},
            {"name": "Vishal-Shekhar", "role": "Music Directors", "wiki_title": "Vishal–Shekhar"}
        ]
    },
    {
        "name": "Interstellar",
        "wiki_file": "Interstellar_film_poster.jpg",
        "rating": 5.0,
        "genres": ["Sci-Fi", "Adventure", "Drama"],
        "languages": ["English", "Hindi"],
        "duration_minutes": 169,
        "age_certification": "UA",
        "release_date": "2014-11-07",
        "trailer_url": "https://www.youtube.com/watch?v=zSWdZVtXT7E",
        "description": "When Earth becomes uninhabitable in the future, a farmer and ex-NASA pilot, Joseph Cooper, is tasked to pilot a spacecraft, along with a team of researchers, to find a new planet for humans through a wormhole near Saturn.",
        "cast": [
            {"name": "Matthew McConaughey", "role": "Joseph Cooper (Ex-NASA Pilot)", "wiki_title": "Matthew McConaughey"},
            {"name": "Anne Hathaway", "role": "Dr. Amelia Brand (Scientist)", "wiki_title": "Anne Hathaway"},
            {"name": "Jessica Chastain", "role": "Murphy 'Murph' Cooper", "wiki_title": "Jessica Chastain"},
            {"name": "Michael Caine", "role": "Professor John Brand", "wiki_title": "Michael Caine"},
            {"name": "Matt Damon", "role": "Dr. Mann", "wiki_title": "Matt Damon"},
            {"name": "Christopher Nolan", "role": "Director & Producer", "wiki_title": "Christopher Nolan"},
            {"name": "Hans Zimmer", "role": "Music Composer", "wiki_title": "Hans Zimmer"}
        ]
    },
    {
        "name": "Avengers: Endgame",
        "wiki_file": "Avengers_Endgame_poster.jpg",
        "rating": 4.9,
        "genres": ["Action", "Sci-Fi", "Adventure"],
        "languages": ["English", "Hindi"],
        "duration_minutes": 181,
        "age_certification": "UA",
        "release_date": "2019-04-26",
        "trailer_url": "https://www.youtube.com/watch?v=TcMBFSGVi1c",
        "description": "After the devastating events of Infinity War, the universe is in ruins. With the help of remaining allies, the Avengers assemble once more in order to reverse Thanos's actions and restore balance to the universe.",
        "cast": [
            {"name": "Robert Downey Jr.", "role": "Tony Stark / Iron Man", "wiki_title": "Robert Downey Jr."},
            {"name": "Chris Evans", "role": "Steve Rogers / Captain America", "wiki_title": "Chris Evans (actor)"},
            {"name": "Scarlett Johansson", "role": "Natasha Romanoff / Black Widow", "wiki_title": "Scarlett Johansson"},
            {"name": "Chris Hemsworth", "role": "Thor Odinson", "wiki_title": "Chris Hemsworth"},
            {"name": "Mark Ruffalo", "role": "Bruce Banner / Hulk", "wiki_title": "Mark Ruffalo"},
            {"name": "Anthony & Joe Russo", "role": "Directors", "wiki_title": "Russo brothers"},
            {"name": "Alan Silvestri", "role": "Music Composer", "wiki_title": "Alan Silvestri"}
        ]
    }
]

# Multiplex Theaters Template with Diverse Interiors
THEATERS_TEMPLATE = [
    {
        "name": "PVR ICON: Gold Class & Laser (Infinity Mall, Versova)",
        "city": "Mumbai",
        "interior_code": "gold-class",
        "time_offset_hours": 3,
    },
    {
        "name": "INOX: Megaplex IMAX (Inorbit Mall, Malad)",
        "city": "Mumbai",
        "interior_code": "imax-laser",
        "time_offset_hours": 6,
    },
    {
        "name": "Cinépolis: VIP 4DX (Viviana Mall, Thane)",
        "city": "Mumbai",
        "interior_code": "vip-lounge",
        "time_offset_hours": 9,
    },
    {
        "name": "PVR: Maison Boutique Cinema (Jio World Drive, BKC)",
        "city": "Mumbai",
        "interior_code": "maison-boutique",
        "time_offset_hours": 12,
    }
]

def seed_database():
    print("=" * 60)
    print("SEEDING AUTHENTIC MOVIES, CAST & CREW, THEATERS & BALCONY SEATS")
    print("=" * 60)

    # 1. Genres & Languages
    genre_cache = {}
    lang_cache = {}
    all_genres = ["Action", "Sci-Fi", "Adventure", "Comedy", "Horror", "Drama", "Thriller", "Biography", "History", "Crime", "Epic"]
    all_langs = [("Hindi", "hi"), ("English", "en"), ("Telugu", "te"), ("Tamil", "ta"), ("Malayalam", "ml"), ("Kannada", "kn")]

    for g_name in all_genres:
        g, _ = Genre.objects.get_or_create(name=g_name, defaults={'slug': g_name.lower().replace(' ', '-')})
        genre_cache[g_name] = g

    for l_name, l_code in all_langs:
        l, _ = Language.objects.get_or_create(name=l_name, defaults={'code': l_code})
        lang_cache[l_name] = l

    print(f"[*] Genres ready: {len(genre_cache)}, Languages ready: {len(lang_cache)}")

    # 2. Populate Cast & Crew and Movies
    for movie_info in MOVIES_DATA:
        m_name = movie_info["name"]
        print(f"\n[+] Processing Movie: {m_name}")

        # Check existing or create
        movie = Movie.objects.filter(name=m_name).first()
        if not movie:
            movie = Movie(name=m_name)

        movie.rating = movie_info["rating"]
        movie.average_rating = movie_info["rating"]
        movie.duration_minutes = movie_info["duration_minutes"]
        movie.age_certification = movie_info["age_certification"]
        movie.release_date = movie_info["release_date"]
        movie.trailer_url = movie_info["trailer_url"]
        movie.description = movie_info["description"]
        movie.is_published = True

        # Fetch authentic movie poster
        poster_bytes = None
        if movie_info.get("wiki_file"):
            p_url = fetch_wiki_file_url(movie_info["wiki_file"])
            if p_url:
                print(f"  -> Downloading authentic poster from: {p_url[:50]}...")
                poster_bytes = download_image_bytes(p_url)

        if poster_bytes:
            filename = f"poster_{m_name.lower().replace(' ', '_').replace(':', '')}.jpg"
            movie.image.save(filename, ContentFile(poster_bytes), save=False)
        elif not movie.image:
            # Fallback SVG poster
            svg_data = create_svg_avatar(m_name, bg_color="#0F172A", text_color="#FF244F")
            filename = f"poster_{m_name.lower().replace(' ', '_').replace(':', '')}.svg"
            movie.image.save(filename, ContentFile(svg_data), save=False)

        movie.save()

        # Link Genres & Languages
        for gn in movie_info.get("genres", []):
            if gn in genre_cache:
                movie.genres.add(genre_cache[gn])
        for ln in movie_info.get("languages", []):
            if ln in lang_cache:
                movie.languages.add(lang_cache[ln])

        # Cast & Crew processing
        movie.cast_members.clear()
        cast_names = []
        for person in movie_info.get("cast", []):
            p_name = person["name"]
            p_role = person["role"]
            cast_names.append(p_name)

            cast_obj = CastMember.objects.filter(name=p_name).first()
            if not cast_obj:
                cast_obj = CastMember(name=p_name, role=p_role)

                # Fetch authentic headshot from Wikipedia
                headshot_bytes = None
                wiki_title = person.get("wiki_title", p_name)
                headshot_url = fetch_wiki_image_url(wiki_title)
                if headshot_url:
                    print(f"    - Fetching headshot for {p_name}...")
                    headshot_bytes = download_image_bytes(headshot_url)

                if headshot_bytes:
                    avatar_fn = f"cast_{p_name.lower().replace(' ', '_')}.jpg"
                    cast_obj.avatar.save(avatar_fn, ContentFile(headshot_bytes), save=False)
                else:
                    avatar_svg = create_svg_avatar(p_name, bg_color="#1E2538", text_color="#10B981")
                    avatar_fn = f"cast_{p_name.lower().replace(' ', '_')}.svg"
                    cast_obj.avatar.save(avatar_fn, ContentFile(avatar_svg), save=False)

                cast_obj.save()
            else:
                cast_obj.role = p_role
                cast_obj.save()

            movie.cast_members.add(cast_obj)

        movie.cast = ", ".join(cast_names)
        movie.save()
        print(f"  [v] Movie '{m_name}' updated with {movie.cast_members.count()} authentic cast members.")

        # 3. Create Multiplex Theaters for this movie
        for t_info in THEATERS_TEMPLATE:
            show_time = timezone.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=t_info["time_offset_hours"])
            theater, created = Theater.objects.get_or_create(
                movie=movie,
                name=t_info["name"],
                defaults={
                    "city": t_info["city"],
                    "time": show_time
                }
            )
            theater.time = show_time
            theater.save()

            # 4. Generate Comprehensive Multi-Tier Seats Including Balcony
            # Check existing seat count
            existing_seats = list(theater.seats.all())
            if len(existing_seats) < 50:
                # Remove older small batch if incomplete
                theater.seats.all().delete()
                new_seats = []

                # Balcony Section: Rows A & B (10 seats each)
                for num in range(1, 11):
                    new_seats.append(Seat(theater=theater, seat_number=f"A{num}"))
                    new_seats.append(Seat(theater=theater, seat_number=f"B{num}"))

                # Prime Executive Section: Rows C, D, E (12 seats each)
                for num in range(1, 13):
                    new_seats.append(Seat(theater=theater, seat_number=f"C{num}"))
                    new_seats.append(Seat(theater=theater, seat_number=f"D{num}"))
                    new_seats.append(Seat(theater=theater, seat_number=f"E{num}"))

                # Classic Standard Section: Rows F, G (12 seats each)
                for num in range(1, 13):
                    new_seats.append(Seat(theater=theater, seat_number=f"F{num}"))
                    new_seats.append(Seat(theater=theater, seat_number=f"G{num}"))

                Seat.objects.bulk_create(new_seats)

            # Ensure ShowSeats exist with distinct tier pricing
            ensure_show_seats_exist(theater)

            # Assign Tiered Pricing & Mark 10-15% of seats as pre-booked
            show_seats_qs = theater.show_seats.select_related('seat')
            for ss in show_seats_qs:
                row = ss.seat.seat_number[0].upper()
                if row in ['A', 'B']:
                    ss.price = 350.00  # Balcony VIP Recliner
                elif row in ['C', 'D', 'E']:
                    ss.price = 250.00  # Prime Executive
                else:
                    ss.price = 180.00  # Classic Standard

                # Simulated 12% booked seats for realistic look
                seat_num = int(ss.seat.seat_number[1:])
                if (row == 'C' and seat_num in [4, 5, 6]) or (row == 'A' and seat_num in [2, 3]) or (row == 'D' and seat_num in [7, 8]):
                    ss.status = ShowSeat.STATUS_BOOKED
                    ss.seat.is_booked = True
                    ss.seat.save(update_fields=['is_booked'])

                ss.save(update_fields=['price', 'status'])

            print(f"  [v] Theater '{theater.name[:35]}...' configured with {theater.seats.count()} seats (Balcony, Prime, Classic).")

    print("\n" + "=" * 60)
    print("DATABASE SEEDING COMPLETED SUCCESSFULLY!")
    print(f"Total Movies: {Movie.objects.count()}")
    print(f"Total Cast Members: {CastMember.objects.count()}")
    print(f"Total Theaters: {Theater.objects.count()}")
    print(f"Total Auditorium Seats: {Seat.objects.count()}")
    print("=" * 60)

if __name__ == '__main__':
    seed_database()
