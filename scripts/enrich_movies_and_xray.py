import os
import sys
import json
import urllib.request
import urllib.parse
from decimal import Decimal

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')

import django
django.setup()

from django.core.files.base import ContentFile
from movies.models import Movie, CastMember, Genre, Language

USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 (BookMySeat/2.0; contact@bookmyseat.local)'

def fetch_wiki_image_url(wiki_title):
    """
    Fetches the highest-resolution official thumbnail/image from Wikipedia REST API.
    """
    clean_title = urllib.parse.quote(wiki_title.replace(' ', '_'))
    url = f'https://en.wikipedia.org/api/rest_v1/page/summary/{clean_title}'
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode('utf-8'))
            img = data.get('originalimage', {}).get('source') or data.get('thumbnail', {}).get('source')
            return img
    except Exception as e:
        print(f"  [!] Wiki lookup failed for '{wiki_title}': {e}")
        return None

def download_image(url):
    """
    Downloads image bytes from a URL.
    """
    if not url:
        return None
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            return r.read()
    except Exception as e:
        print(f"  [!] Image download failed from '{url}': {e}")
        return None

def create_svg_avatar(name, bg_color="#1E2538", text_color="#E50914"):
    """
    Fallback avatar SVG with initials if Wikipedia image download fails.
    """
    parts = name.split()
    initials = ("".join([p[0].upper() for p in parts[:2]])) if parts else "CB"
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">
        <rect width="100%" height="100%" fill="{bg_color}"/>
        <circle cx="150" cy="150" r="120" fill="none" stroke="{text_color}" stroke-width="6" opacity="0.5"/>
        <text x="50%" y="54%" font-family="Arial, Helvetica, sans-serif" font-size="88" font-weight="bold" fill="{text_color}" text-anchor="middle" dominant-baseline="middle">{initials}</text>
    </svg>'''
    return svg.encode('utf-8')

# The complete theatrical movies catalogue with verified posters, working trailers, and rich X-Ray cast & crew
MOVIES_ENRICHMENT = [
    {
        'id': 2,
        'name': 'Bhool Bhulaiyaa 3',
        'wiki_poster': 'Bhool_Bhulaiyaa_3',
        'trailer_url': 'https://www.youtube.com/watch?v=6YMY62tMLUA',
        'cast_crew': [
            {
                'name': 'Kartik Aaryan',
                'role': 'Lead Actor',
                'character_name': 'Rooh Baba / Ruhan',
                'department': 'Cast',
                'wiki_title': 'Kartik_Aaryan',
                'bio': 'Kartik Aaryan reprises his celebrated role as Rooh Baba, an eccentric con-artist turned paranormal problem solver caught in Bengal\'s darkest supernatural rivalry.'
            },
            {
                'name': 'Vidya Balan',
                'role': 'Lead Actress',
                'character_name': 'Manjulika',
                'department': 'Cast',
                'wiki_title': 'Vidya_Balan',
                'bio': 'Vidya Balan makes a legendary comeback as the iconic spirit Manjulika, bringing spine-chilling intensity and mesmerizing classical dance.'
            },
            {
                'name': 'Madhuri Dixit',
                'role': 'Lead Actress',
                'character_name': 'Mandira / Anjulika',
                'department': 'Cast',
                'wiki_title': 'Madhuri_Dixit',
                'bio': 'The queen of Indian cinema stars in a mysterious regal role that unravels the ancestral curse haunting the Bengal palace.'
            },
            {
                'name': 'Triptii Dimri',
                'role': 'Lead Actress',
                'character_name': 'Meera',
                'department': 'Cast',
                'wiki_title': 'Triptii_Dimri',
                'bio': 'Triptii Dimri plays Meera, the mysterious royal heiress whose family secrets lure Rooh Baba into danger.'
            },
            {
                'name': 'Rajpal Yadav',
                'role': 'Supporting Actor',
                'character_name': 'Chhote Pandit',
                'department': 'Cast',
                'wiki_title': 'Rajpal_Yadav',
                'bio': 'Rajpal Yadav returns with his fan-favorite comedic genius as Chhote Pandit, tormented by ghosts and superstitions.'
            },
            {
                'name': 'Anees Bazmee',
                'role': 'Director',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Anees_Bazmee',
                'bio': 'Master comedy director Anees Bazmee helms this high-voltage horror-comedy spectacle blending supernatural scares with laugh-out-loud humor.'
            },
            {
                'name': 'Pritam',
                'role': 'Music Composer',
                'character_name': '',
                'department': 'Music',
                'wiki_title': 'Pritam',
                'bio': 'Renowned composer Pritam crafts the electrifying musical score, recreating the haunting title track and epic dance showdown.'
            }
        ]
    },
    {
        'id': 4,
        'name': 'Devara: Part 1',
        'wiki_poster': 'Devara:_Part_1',
        'trailer_url': 'https://www.youtube.com/watch?v=NcCYq3bvlJM',
        'cast_crew': [
            {
                'name': 'N. T. Rama Rao Jr.',
                'role': 'Lead Actor',
                'character_name': 'Devara & Vara',
                'department': 'Cast',
                'wiki_title': 'N._T._Rama_Rao_Jr.',
                'bio': 'Jr NTR commands the screen in dual roles as Devara, the fierce coastal chieftain protecting the seas, and Vara, his peace-loving son.'
            },
            {
                'name': 'Saif Ali Khan',
                'role': 'Main Antagonist',
                'character_name': 'Bhaira',
                'department': 'Cast',
                'wiki_title': 'Saif_Ali_Khan',
                'bio': 'Saif Ali Khan delivers a menacing Telugu debut performance as Bhaira, a treacherous pirate warlord plotting against Devara.'
            },
            {
                'name': 'Janhvi Kapoor',
                'role': 'Lead Actress',
                'character_name': 'Thangam',
                'department': 'Cast',
                'wiki_title': 'Janhvi_Kapoor',
                'bio': 'Janhvi Kapoor shines in her South debut as Thangam, a spirited coastal village woman in love with Vara.'
            },
            {
                'name': 'Koratala Siva',
                'role': 'Director & Writer',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Koratala_Siva',
                'bio': 'Acclaimed filmmaker Koratala Siva directs this high-stakes maritime action epic exploring honor, betrayal, and generational vengeance.'
            },
            {
                'name': 'Anirudh Ravichander',
                'role': 'Music Director',
                'character_name': '',
                'department': 'Music',
                'wiki_title': 'Anirudh_Ravichander',
                'bio': 'Anirudh Ravichander provides a thunderous, viral background score and chart-topping songs including "Fear Song" and "Chuttamalle".'
            }
        ]
    },
    {
        'id': 3,
        'name': '12th Fail',
        'wiki_poster': '12th_Fail',
        'trailer_url': 'https://www.youtube.com/watch?v=KjbtuqENvVE',
        'cast_crew': [
            {
                'name': 'Vikrant Massey',
                'role': 'Lead Actor',
                'character_name': 'Manoj Kumar Sharma',
                'department': 'Cast',
                'wiki_title': 'Vikrant_Massey',
                'bio': 'Vikrant Massey won widespread critical acclaim and the Filmfare Best Actor Critics Award for his deeply moving portrayal of IPS Manoj Sharma.'
            },
            {
                'name': 'Medha Shankar',
                'role': 'Lead Actress',
                'character_name': 'Shraddha Joshi',
                'department': 'Cast',
                'wiki_title': 'Medha_Shankr',
                'bio': 'Medha Shankar delivers an inspiring performance as Shraddha Joshi, who supports Manoj through grueling UPSC examinations.'
            },
            {
                'name': 'Anant V Joshi',
                'role': 'Supporting Actor',
                'character_name': 'Pritam Pandey',
                'department': 'Cast',
                'wiki_title': 'Anant_V_Joshi',
                'bio': 'Anant V Joshi plays Pritam, Manoj\'s loyal companion who narrates the heartfelt journey of struggle and grit.'
            },
            {
                'name': 'Vidhu Vinod Chopra',
                'role': 'Director & Screenwriter',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Vidhu_Vinod_Chopra',
                'bio': 'Legendary filmmaker Vidhu Vinod Chopra crafts an emotional masterpiece on hope, honesty, and starting again after failure.'
            },
            {
                'name': 'Shantanu Moitra',
                'role': 'Music Composer',
                'character_name': '',
                'department': 'Music',
                'wiki_title': 'Shantanu_Moitra',
                'bio': 'Shantanu Moitra composes the soul-stirring inspirational soundtrack including "Restart" and "Bolo Na".'
            }
        ]
    },
    {
        'id': 31,
        'name': 'The Greatest of All Time (GOAT)',
        'wiki_poster': 'The_Greatest_of_All_Time',
        'trailer_url': 'https://www.youtube.com/watch?v=tb37SwBvRoQ',
        'cast_crew': [
            {
                'name': 'Vijay',
                'role': 'Lead Actor',
                'character_name': 'Gandhi & Jeevan',
                'department': 'Cast',
                'wiki_title': 'Vijay_(actor)',
                'bio': 'Thalapathy Vijay commands this spy action thriller in dual roles as a veteran field agent and his cloned son seeking revenge.'
            },
            {
                'name': 'Prashanth',
                'role': 'Supporting Actor',
                'character_name': 'Sunil Thiagarajan',
                'department': 'Cast',
                'wiki_title': 'Prashanth_(actor)',
                'bio': 'Top Tamil star Prashanth plays Sunil, a loyal fellow SATS squad member fighting alongside Gandhi.'
            },
            {
                'name': 'Prabhu Deva',
                'role': 'Supporting Actor',
                'character_name': 'Kalyan Sundaram',
                'department': 'Cast',
                'wiki_title': 'Prabhu_Deva',
                'bio': 'Iconic actor-choreographer Prabhu Deva portrays Kalyan, a tactical specialist in the elite anti-terrorism unit.'
            },
            {
                'name': 'Venkat Prabhu',
                'role': 'Director & Screenwriter',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Venkat_Prabhu',
                'bio': 'Filmmaker Venkat Prabhu helms this ambitious sci-fi action spectacle filled with unpredictable plot twists and high-octane chases.'
            },
            {
                'name': 'Yuvan Shankar Raja',
                'role': 'Music Composer',
                'character_name': '',
                'department': 'Music',
                'wiki_title': 'Yuvan_Shankar_Raja',
                'bio': 'Yuvan Shankar Raja composes the fast-paced electronic action soundtrack and pulsating background score.'
            }
        ]
    },
    {
        'id': 25,
        'name': 'Deadpool & Wolverine',
        'wiki_poster': 'Deadpool_%26_Wolverine',
        'trailer_url': 'https://www.youtube.com/watch?v=73_1biulkYk',
        'cast_crew': [
            {
                'name': 'Ryan Reynolds',
                'role': 'Lead Actor & Producer',
                'character_name': 'Wade Wilson / Deadpool',
                'department': 'Cast',
                'wiki_title': 'Ryan_Reynolds',
                'bio': 'Ryan Reynolds returns as the Merc with a Mouth, teaming up with Wolverine to save his timeline in Marvel\'s biggest box-office blockbuster.'
            },
            {
                'name': 'Hugh Jackman',
                'role': 'Lead Actor',
                'character_name': 'Logan / Wolverine',
                'department': 'Cast',
                'wiki_title': 'Hugh_Jackman',
                'bio': 'Hugh Jackman dons the iconic yellow-and-blue suit for the first time, delivering an unforgettable, emotional performance.'
            },
            {
                'name': 'Emma Corrin',
                'role': 'Main Antagonist',
                'character_name': 'Cassandra Nova',
                'department': 'Cast',
                'wiki_title': 'Emma_Corrin',
                'bio': 'Golden Globe winner Emma Corrin portrays Cassandra Nova, Charles Xavier\'s telepathic twin ruler of the Void.'
            },
            {
                'name': 'Shawn Levy',
                'role': 'Director & Writer',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Shawn_Levy',
                'bio': 'Shawn Levy directs this mega-hit superhero team-up packed with multiversal cameos, sharp comedy, and explosive combat.'
            }
        ]
    },
    {
        'id': 5,
        'name': 'Inside Out 2',
        'wiki_poster': 'Inside_Out_2_(film)',
        'trailer_url': 'https://www.youtube.com/watch?v=LEjhY15eCx0',
        'cast_crew': [
            {
                'name': 'Amy Poehler',
                'role': 'Voice Lead',
                'character_name': 'Joy (Voice)',
                'department': 'Cast',
                'wiki_title': 'Amy_Poehler',
                'bio': 'Amy Poehler voices Joy, striving to keep teenager Riley\'s sense of self bright as new complex emotions arrive.'
            },
            {
                'name': 'Maya Hawke',
                'role': 'Voice Lead',
                'character_name': 'Anxiety (Voice)',
                'department': 'Cast',
                'wiki_title': 'Maya_Hawke',
                'bio': 'Maya Hawke delivers a breakout voice performance as Anxiety, shaking up Headquarters during Riley\'s teenage transition.'
            },
            {
                'name': 'Phyllis Smith',
                'role': 'Voice Lead',
                'character_name': 'Sadness (Voice)',
                'department': 'Cast',
                'wiki_title': 'Phyllis_Smith',
                'bio': 'Phyllis Smith returns as Sadness, offering wisdom and emotional balance in Pixar\'s highest-grossing animation of all time.'
            },
            {
                'name': 'Kelsey Mann',
                'role': 'Director',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Kelsey_Mann',
                'bio': 'Kelsey Mann makes his feature directorial debut, crafting a universally acclaimed exploration of adolescent identity.'
            }
        ]
    },
    {
        'id': 26,
        'name': 'Shaitaan',
        'wiki_poster': 'Shaitaan_(2024_film)',
        'trailer_url': 'https://www.youtube.com/watch?v=A_HQdwRDRrw',
        'cast_crew': [
            {
                'name': 'Ajay Devgn',
                'role': 'Lead Actor & Producer',
                'character_name': 'Kabir Rishi',
                'department': 'Cast',
                'wiki_title': 'Ajay_Devgn',
                'bio': 'Ajay Devgn plays a desperate father fighting against a sinister black magic practitioner holding his family hostage.'
            },
            {
                'name': 'R. Madhavan',
                'role': 'Main Antagonist',
                'character_name': 'Vanraj Kashyap',
                'department': 'Cast',
                'wiki_title': 'R._Madhavan',
                'bio': 'R. Madhavan gives a bone-chilling, critically lauded performance as Vanraj, an evil hypnotist exerting supernatural control.'
            },
            {
                'name': 'Jyotika',
                'role': 'Lead Actress',
                'character_name': 'Jyoti Rishi',
                'department': 'Cast',
                'wiki_title': 'Jyothika',
                'bio': 'Jyotika makes a powerful Hindi cinema return as a fierce mother battling to reclaim her daughter from hypnotic bondage.'
            },
            {
                'name': 'Vikas Bahl',
                'role': 'Director',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Vikas_Bahl',
                'bio': 'National Award-winning director Vikas Bahl creates an edge-of-the-seat psychological horror thriller.'
            },
            {
                'name': 'Amit Trivedi',
                'role': 'Music Director',
                'character_name': '',
                'department': 'Music',
                'wiki_title': 'Amit_Trivedi',
                'bio': 'Amit Trivedi composes the eerie, atmospheric score that amplifies the film\'s psychological dread.'
            }
        ]
    },
    {
        'id': 27,
        'name': 'Bad Newz',
        'wiki_poster': 'Bad_Newz',
        'trailer_url': 'https://www.youtube.com/watch?v=uV50UfcIT68',
        'cast_crew': [
            {
                'name': 'Vicky Kaushal',
                'role': 'Lead Actor',
                'character_name': 'Akhil Chadha',
                'department': 'Cast',
                'wiki_title': 'Vicky_Kaushal',
                'bio': 'Vicky Kaushal brings high comedic energy and charm as Akhil Chadha, a spirited Delhi boy in a wild romantic predicament.'
            },
            {
                'name': 'Triptii Dimri',
                'role': 'Lead Actress',
                'character_name': 'Saloni Bagga',
                'department': 'Cast',
                'wiki_title': 'Triptii_Dimri',
                'bio': 'Triptii Dimri stars as ambitious chef Saloni Bagga navigating an extraordinary case of heteropaternal superfecundation.'
            },
            {
                'name': 'Ammy Virk',
                'role': 'Lead Actor',
                'character_name': 'Gurbir Pannu',
                'department': 'Cast',
                'wiki_title': 'Ammy_Virk',
                'bio': 'Punjabi superstar Ammy Virk delivers deadpan comedic brilliance as mild-mannered competitor Gurbir.'
            },
            {
                'name': 'Anand Tiwari',
                'role': 'Director',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Anand_Tiwari',
                'bio': 'Anand Tiwari directs this refreshing modern comedy of errors produced by Dharma Productions.'
            }
        ]
    },
    {
        'id': 28,
        'name': 'Article 370',
        'wiki_poster': 'Article_370_(film)',
        'trailer_url': 'https://www.youtube.com/watch?v=Nwce9WwkcMg',
        'cast_crew': [
            {
                'name': 'Yami Gautam',
                'role': 'Lead Actress',
                'character_name': 'Zooni Haksar',
                'department': 'Cast',
                'wiki_title': 'Yami_Gautam',
                'bio': 'Yami Gautam delivers an intense, gritty performance as NIA field agent Zooni Haksar leading confidential anti-terror operations.'
            },
            {
                'name': 'Priyamani',
                'role': 'Supporting Actress',
                'character_name': 'Rajeshwari Swaminathan',
                'department': 'Cast',
                'wiki_title': 'Priyamani',
                'bio': 'National Award-winner Priyamani portrays a sharp Prime Minister\'s Office secretary coordinating high-stakes constitutional diplomacy.'
            },
            {
                'name': 'Arun Govil',
                'role': 'Supporting Actor',
                'character_name': 'The Prime Minister',
                'department': 'Cast',
                'wiki_title': 'Arun_Govil',
                'bio': 'Veteran actor Arun Govil depicts the nation\'s resolute Prime Minister overseeing historic state reforms.'
            },
            {
                'name': 'Aditya Suhas Jambhale',
                'role': 'Director',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Aditya_Suhas_Jambhale',
                'bio': 'Two-time National Award-winning filmmaker Aditya Jambhale crafts an authentic, fast-paced political action thriller.'
            }
        ]
    },
    {
        'id': 29,
        'name': 'Chandu Champion',
        'wiki_poster': 'Chandu_Champion',
        'trailer_url': 'https://www.youtube.com/watch?v=IHQQK_Wn5DM',
        'cast_crew': [
            {
                'name': 'Kartik Aaryan',
                'role': 'Lead Actor',
                'character_name': 'Murlikant Petkar',
                'department': 'Cast',
                'wiki_title': 'Kartik_Aaryan',
                'bio': 'Kartik Aaryan undergoes an astonishing physical transformation to embody India\'s first Paralympic gold medalist Murlikant Petkar.'
            },
            {
                'name': 'Vijay Raaz',
                'role': 'Supporting Actor',
                'character_name': 'Tiger Ali (Coach)',
                'department': 'Cast',
                'wiki_title': 'Vijay_Raaz',
                'bio': 'Vijay Raaz delivers a heartfelt, memorable performance as coach Tiger Ali, guiding Chandu through boxing and swimming triumph.'
            },
            {
                'name': 'Bhuvan Arora',
                'role': 'Supporting Actor',
                'character_name': 'Garnail Singh',
                'department': 'Cast',
                'wiki_title': 'Bhuvan_Arora',
                'bio': 'Bhuvan Arora plays Chandu\'s staunch military comrade in the 1965 war.'
            },
            {
                'name': 'Kabir Khan',
                'role': 'Director & Screenwriter',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Kabir_Khan_(director)',
                'bio': 'Celebrated filmmaker Kabir Khan brings an epic biographical drama celebrating extraordinary human endurance.'
            },
            {
                'name': 'Pritam',
                'role': 'Music Composer',
                'character_name': '',
                'department': 'Music',
                'wiki_title': 'Pritam',
                'bio': 'Pritam composes the rousing motivational soundtrack featuring the anthem "Satyanaas" and "Tu Hai Champion".'
            }
        ]
    },
    {
        'id': 30,
        'name': 'Despicable Me 4',
        'wiki_poster': 'Despicable_Me_4',
        'trailer_url': 'https://www.youtube.com/watch?v=qQlr9-rF32A',
        'cast_crew': [
            {
                'name': 'Steve Carell',
                'role': 'Voice Lead',
                'character_name': 'Gru (Voice)',
                'department': 'Cast',
                'wiki_title': 'Steve_Carell',
                'bio': 'Steve Carell returns with iconic voice acting as Gru, balancing fatherhood with fighting a villainous French nemesis.'
            },
            {
                'name': 'Kristen Wiig',
                'role': 'Voice Lead',
                'character_name': 'Lucy Wilde (Voice)',
                'department': 'Cast',
                'wiki_title': 'Kristen_Wiig',
                'bio': 'Kristen Wiig voices Anti-Villain League super-agent Lucy, protecting her family with wit and high-tech gadgets.'
            },
            {
                'name': 'Will Ferrell',
                'role': 'Main Antagonist',
                'character_name': 'Maxime Le Mal (Voice)',
                'department': 'Cast',
                'wiki_title': 'Will_Ferrell',
                'bio': 'Comedy titan Will Ferrell voices Maxime Le Mal, a cockroach-obsessed supervillain out for vengeance.'
            },
            {
                'name': 'Chris Renaud',
                'role': 'Director',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Chris_Renaud_(animator)',
                'bio': 'Oscar-nominated animation veteran Chris Renaud delivers an action-packed, gag-filled family spectacle.'
            }
        ]
    },
    {
        'id': 1,
        'name': 'The Avengers',
        'wiki_poster': 'The_Avengers_(2012_film)',
        'trailer_url': 'https://www.youtube.com/watch?v=eOrNdBpGMv8',
        'cast_crew': [
            {
                'name': 'Robert Downey Jr.',
                'role': 'Lead Actor',
                'character_name': 'Tony Stark / Iron Man',
                'department': 'Cast',
                'wiki_title': 'Robert_Downey_Jr.',
                'bio': 'Robert Downey Jr. defines the superhero genre as genius billionaire Tony Stark leading the Avengers assemble.'
            },
            {
                'name': 'Chris Evans',
                'role': 'Lead Actor',
                'character_name': 'Steve Rogers / Captain America',
                'department': 'Cast',
                'wiki_title': 'Chris_Evans_(actor)',
                'bio': 'Chris Evans portrays Captain America, the moral anchor and tactical battlefield leader of Earth\'s mightiest heroes.'
            },
            {
                'name': 'Scarlett Johansson',
                'role': 'Lead Actress',
                'character_name': 'Natasha Romanoff / Black Widow',
                'department': 'Cast',
                'wiki_title': 'Scarlett_Johansson',
                'bio': 'Scarlett Johansson stars as the elite S.H.I.E.L.D. master spy and martial arts combatant.'
            },
            {
                'name': 'Mark Ruffalo',
                'role': 'Lead Actor',
                'character_name': 'Bruce Banner / The Hulk',
                'department': 'Cast',
                'wiki_title': 'Mark_Ruffalo',
                'bio': 'Mark Ruffalo brings nuance and unstoppable fury to Dr. Bruce Banner and his monstrous green alter ego.'
            },
            {
                'name': 'Joss Whedon',
                'role': 'Director & Screenwriter',
                'character_name': '',
                'department': 'Directing',
                'wiki_title': 'Joss_Whedon',
                'bio': 'Joss Whedon helms the revolutionary cinematic crossover that reshaped global blockbuster filmmaking.'
            },
            {
                'name': 'Alan Silvestri',
                'role': 'Music Composer',
                'character_name': '',
                'department': 'Music',
                'wiki_title': 'Alan_Silvestri',
                'bio': 'Grammy and Emmy-winning maestro Alan Silvestri composed the legendary, triumphant Avengers Theme.'
            }
        ]
    }
]

print("Starting Movie & X-Ray Cast Enrichment...")

for item in MOVIES_ENRICHMENT:
    mid = item['id']
    mname = item['name']
    movie = Movie.objects.filter(id=mid).first()
    if not movie:
        print(f"[!] Movie ID {mid} ({mname}) not found!")
        continue

    print(f"\nProcessing Movie #{mid}: {mname}")

    # 1. Update Trailer URL
    if item.get('trailer_url'):
        movie.trailer_url = item['trailer_url']
        print(f"  [v] Trailer URL updated -> {movie.trailer_url}")

    # 2. Fetch and set Official Poster
    wiki_p = item.get('wiki_poster')
    if wiki_p:
        poster_url = fetch_wiki_image_url(wiki_p)
        if poster_url:
            print(f"  [v] Found Wikipedia poster: {poster_url}")
            p_bytes = download_image(poster_url)
            if p_bytes:
                fname = f"poster_{movie.slug or mid}.jpg"
                movie.image.save(fname, ContentFile(p_bytes), save=False)
                print(f"  [v] Saved official poster as media/movies/{fname}")
            else:
                print(f"  [!] Failed downloading poster bytes from {poster_url}")
        else:
            print(f"  [!] Could not find wiki image for {wiki_p}")

    movie.save()

    # 3. Process Cast & Crew
    movie.cast_members.clear()
    cast_names = []

    for member in item.get('cast_crew', []):
        c_name = member['name']
        c_role = member['role']
        c_char = member.get('character_name', '')
        c_dept = member.get('department', 'Cast')
        c_bio = member.get('bio', '')
        c_wiki = member.get('wiki_title', c_name)

        cast_names.append(c_name)

        cast_obj, created = CastMember.objects.get_or_create(
            name=c_name,
            defaults={
                'role': c_role,
                'character_name': c_char,
                'department': c_dept,
                'bio': c_bio
            }
        )
        cast_obj.role = c_role
        cast_obj.character_name = c_char
        cast_obj.department = c_dept
        cast_obj.bio = c_bio

        # Check or fetch avatar
        if not cast_obj.avatar:
            headshot_url = fetch_wiki_image_url(c_wiki)
            if headshot_url:
                print(f"    - Fetching headshot for {c_name}...")
                h_bytes = download_image(headshot_url)
                if h_bytes:
                    avatar_fn = f"cast_{c_name.lower().replace(' ', '_').replace('.', '')}.jpg"
                    cast_obj.avatar.save(avatar_fn, ContentFile(h_bytes), save=False)
                else:
                    avatar_svg = create_svg_avatar(c_name)
                    avatar_fn = f"cast_{c_name.lower().replace(' ', '_').replace('.', '')}.svg"
                    cast_obj.avatar.save(avatar_fn, ContentFile(avatar_svg), save=False)
            else:
                avatar_svg = create_svg_avatar(c_name)
                avatar_fn = f"cast_{c_name.lower().replace(' ', '_').replace('.', '')}.svg"
                cast_obj.avatar.save(avatar_fn, ContentFile(avatar_svg), save=False)

        cast_obj.save()
        movie.cast_members.add(cast_obj)

    if cast_names:
        movie.cast = ", ".join(cast_names)
        movie.save()

    print(f"  [v] Movie now has {movie.cast_members.count()} authentic X-Ray cast & crew members.")

print("\n--- ALL ENRICHMENT COMPLETE ---")
