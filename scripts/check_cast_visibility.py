import urllib.request
import re

for movie_id, name in [(16, 'Kalki 2898 AD'), (21, 'Animal'), (17, 'Stree 2'), (19, 'Dune: Part Two')]:
    with urllib.request.urlopen(f'http://127.0.0.1:8000/movies/{movie_id}/') as resp:
        html = resp.read().decode('utf-8')
        total_rows = len(re.findall(r'class="[^"]*cast-list-row[^"]*"', html))
        hidden_rows = len(re.findall(r'class="[^"]*cast-extra-hidden[^"]*"', html))
        visible_initially = total_rows - hidden_rows
        has_btn = 'View More' in html
        print(f"{name} (ID {movie_id}): Total Cast={total_rows}, Hidden Rows={hidden_rows}, Visible Initially={visible_initially}, Has 'View More' Button={has_btn}")
