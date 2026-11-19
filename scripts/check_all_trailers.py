import django, os, sys, urllib.request, re, json
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'bookmyseat.settings')
django.setup()
from movies.models import Movie

headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}

for m in Movie.objects.all():
    vid = m.get_youtube_video_id()
    if not vid:
        print(f"Movie {m.id} ({m.name}): NO VIDEO ID")
        continue
    
    # 1. Test oembed
    try:
        req = urllib.request.Request(f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid}&format=json", headers=headers)
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            title = data.get('title', '')
    except Exception as e:
        print(f"Movie {m.id} ({m.name}) [{vid}]: OEMBED FAILED -> {e}")
        continue

    # 2. Test playableInEmbed on watch page
    try:
        req2 = urllib.request.Request(f"https://www.youtube.com/watch?v={vid}", headers=headers)
        with urllib.request.urlopen(req2) as resp2:
            html = resp2.read().decode('utf-8', errors='ignore')
            m_embed = re.search(r'"playableInEmbed":(true|false)', html)
            playable = m_embed.group(1) if m_embed else 'not found'
            print(f"Movie {m.id} ({m.name}) [{vid}]: playableInEmbed={playable} - {title[:50]}")
    except Exception as e:
        print(f"Movie {m.id} ({m.name}) [{vid}]: WATCH PAGE FAILED -> {e}")
