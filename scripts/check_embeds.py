import urllib.request
import re

vids = [
    ('Animal (Current Teaser)', 'Dydmpfo68DA'),
    ('Animal (Official Trailer)', '8FkLRU81nd4'),
    ('Kalki 2898 AD', 'kQDd1AhGIHk'),
    ('Stree 2', 'VlvOgk5BHS4'),
    ('Dune: Part Two', 'Way9Dexny3w'),
    ('Fighter', '6amIq_mP4xM'),
    ('Jawan', 'COv52Qyctws'),
    ('Oppenheimer', 'uYPbbksJxIg'),
    ('Avengers: Endgame', 'TcMBFSGVi1c'),
    ('Interstellar', 'zSWdZVtXT7E')
]

for name, vid in vids:
    req = urllib.request.Request(f'https://www.youtube.com/watch?v={vid}', headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
    try:
        with urllib.request.urlopen(req) as resp:
            html = resp.read().decode('utf-8', errors='ignore')
            m = re.search(r'"playableInEmbed":(true|false)', html)
            playable = m.group(1) if m else 'not found'
            m_age = re.search(r'"isAgeRestricted":(true|false)', html)
            age = m_age.group(1) if m_age else 'not found'
            m_embed = re.search(r'"isEmbeddable":(true|false)', html)
            embed = m_embed.group(1) if m_embed else 'not found'
            m_status = re.search(r'"playabilityStatus":\s*\{"status":"([^"]+)"', html)
            status = m_status.group(1) if m_status else 'not found'
            print(f"{name} ({vid}): status={status}, playableInEmbed={playable}, isEmbeddable={embed}, isAgeRestricted={age}")
    except Exception as e:
        print(f"{name}: {e}")
