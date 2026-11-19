import urllib.request
import re

req = urllib.request.Request('https://www.youtube.com/watch?v=sk8xDh3Tlt0', headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
with urllib.request.urlopen(req) as resp:
    html = resp.read().decode('utf-8', errors='ignore')
    m = re.search(r'"playableInEmbed":(true|false)', html)
    print('Animal sk8xDh3Tlt0 playableInEmbed:', m.group(1) if m else 'not found')
