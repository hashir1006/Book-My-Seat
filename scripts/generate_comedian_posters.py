import os
from PIL import Image, ImageDraw, ImageFont

os.makedirs('media/movies', exist_ok=True)
os.makedirs('media/cast', exist_ok=True)

shows = [
    {
        'key': 'samay',
        'name': 'Samay Raina',
        'title': 'Samay Raina: Unfiltered Live',
        'subtitle': 'The Habitat Special • Mumbai',
        'tag': 'DARK COMEDY • CROWD WORK',
        'color': (245, 158, 11)  # Amber
    },
    {
        'key': 'munawar',
        'name': 'Munawar Faruqui',
        'title': 'Munawar Faruqui: Dhandho Live',
        'subtitle': 'Live at The Habitat Khar',
        'tag': 'STAND-UP • STORYTELLING',
        'color': (239, 68, 68)  # Red
    },
    {
        'key': 'kamra',
        'name': 'Kunal Kamra',
        'title': 'Kunal Kamra: Fresh Material',
        'subtitle': 'Exclusive Club Session • Khar',
        'tag': 'SATIRE • TOPICAL COMEDY',
        'color': (59, 130, 246)  # Blue
    },
    {
        'key': 'abhishek',
        'name': 'Abhishek Upmanyu',
        'title': 'Abhishek Upmanyu: Toxic Live',
        'subtitle': 'Live at The Habitat Mumbai',
        'tag': 'OBSERVATIONAL • BESTSELLER',
        'color': (168, 85, 247)  # Purple
    },
    {
        'key': 'zakir',
        'name': 'Zakir Khan',
        'title': 'Zakir Khan: Live at The Habitat',
        'subtitle': 'An Intimate Evening of Stories',
        'tag': 'POETIC • HEARTWARMING',
        'color': (234, 179, 8)  # Yellow
    },
    {
        'key': 'bassi',
        'name': 'Anubhav Singh Bassi',
        'title': 'Anubhav Singh Bassi: Kisi Ko Batana Mat',
        'subtitle': 'Live Stand-up at The Habitat',
        'tag': 'STORYTELLING • HOSTEL CHRONICLES',
        'color': (16, 185, 129)  # Emerald
    },
    {
        'key': 'harsh',
        'name': 'Harsh Gujral',
        'title': 'Harsh Gujral: Jo Bolta Hai Wohi Hota Hai',
        'subtitle': 'High-Energy Roast Session • The Habitat',
        'tag': 'CROWD ROAST • NON-STOP PUNCHLINES',
        'color': (249, 115, 22)  # Orange
    }
]

# Try to find a standard Windows TTF font, else fallback to default
title_font = None
badge_font = None
info_font = None
for font_candidate in ['C:/Windows/Fonts/segoeuib.ttf', 'C:/Windows/Fonts/arialbd.ttf']:
    if os.path.exists(font_candidate):
        try:
            title_font = ImageFont.truetype(font_candidate, 28)
            badge_font = ImageFont.truetype(font_candidate, 16)
            info_font = ImageFont.truetype(font_candidate, 18)
            break
        except Exception:
            pass

for s in shows:
    key = s['key']
    src_path = f"media/comedians/{key}.jpg"
    im = Image.open(src_path).convert('RGB')
    
    # 1. Cast avatar (300x300)
    w, h = im.size
    min_dim = min(w, h)
    left = (w - min_dim) // 2
    top = (h - min_dim) // 4
    crop_sq = im.crop((left, top, left + min_dim, top + min_dim))
    avatar = crop_sq.resize((300, 300), Image.Resampling.LANCZOS)
    avatar.save(f"media/cast/cast_{key}.jpg", quality=92)
    
    # 2. Vertical Poster (600x900)
    poster = Image.new('RGB', (600, 900), color=(10, 14, 26))
    target_w, target_h = 600, 560
    scale = max(target_w / w, target_h / h)
    scaled_w, scaled_h = int(w * scale), int(h * scale)
    im_scaled = im.resize((scaled_w, scaled_h), Image.Resampling.LANCZOS)
    crop_x = (scaled_w - target_w) // 2
    crop_y = max(0, (scaled_h - target_h) // 6)
    im_cropped = im_scaled.crop((crop_x, crop_y, crop_x + target_w, crop_y + target_h))
    poster.paste(im_cropped, (0, 0))
    
    # Gradient overlay
    overlay = Image.new('RGBA', (600, 900), (0, 0, 0, 0))
    draw_ov = ImageDraw.Draw(overlay)
    for y in range(320, 900):
        alpha = int(255 * min(1.0, (y - 320) / 220))
        draw_ov.line([(0, y), (600, y)], fill=(10, 14, 26, alpha))
    
    poster_blended = Image.alpha_composite(poster.convert('RGBA'), overlay).convert('RGB')
    draw = ImageDraw.Draw(poster_blended)
    
    # Top badge
    draw.rectangle([(20, 20), (250, 52)], fill=(0, 0, 0, 210), outline=s['color'], width=2)
    draw.text((32, 28), "THE HABITAT MUMBAI", fill=s['color'], font=badge_font)
    
    # Live pill
    draw.rectangle([(480, 20), (580, 52)], fill=(220, 38, 38, 240))
    draw.text((505, 28), "LIVE", fill=(255, 255, 255), font=badge_font)
    
    # Bottom info
    draw.rectangle([(30, 570), (380, 602)], fill=(15, 23, 42, 230), outline=(51, 65, 85), width=1)
    draw.text((40, 577), s['tag'], fill=(148, 163, 184), font=badge_font)
    
    draw.text((30, 615), s['title'], fill=(255, 255, 255), font=title_font)
    draw.text((30, 660), s['subtitle'], fill=s['color'], font=info_font)
    draw.text((30, 700), "Venue: The Habitat, Khar West, Mumbai", fill=(203, 213, 225), font=info_font)
    draw.text((30, 730), "Hindi / Hinglish • Age 16+ • 75 Mins • Live Club", fill=(148, 163, 184), font=info_font)
    
    # CTA button
    draw.rectangle([(30, 785), (570, 845)], fill=(225, 29, 72), outline=(244, 63, 94), width=1)
    draw.text((150, 805), "BOOK SEATS AT THE HABITAT", fill=(255, 255, 255), font=title_font)
    
    poster_path = f"media/movies/poster_show_{key}.jpg"
    poster_blended.save(poster_path, quality=92)
    
    # 3. Horizontal Banner (1200x500)
    banner = Image.new('RGB', (1200, 500), color=(10, 14, 26))
    banner_w, banner_h = 600, 500
    scale_b = max(banner_w / w, banner_h / h)
    sb_w, sb_h = int(w * scale_b), int(h * scale_b)
    im_b = im.resize((sb_w, sb_h), Image.Resampling.LANCZOS)
    im_b_crop = im_b.crop(((sb_w - banner_w) // 2, 0, (sb_w - banner_w) // 2 + banner_w, banner_h))
    banner.paste(im_b_crop, (600, 0))
    
    ov_b = Image.new('RGBA', (1200, 500), (0, 0, 0, 0))
    draw_b = ImageDraw.Draw(ov_b)
    for x in range(500, 850):
        alpha = int(255 * (1.0 - (x - 500) / 350))
        draw_b.line([(x, 0), (x, 500)], fill=(10, 14, 26, alpha))
    for x in range(0, 501):
        draw_b.line([(x, 0), (x, 500)], fill=(10, 14, 26, 255))
        
    banner_blended = Image.alpha_composite(banner.convert('RGBA'), ov_b).convert('RGB')
    draw_bf = ImageDraw.Draw(banner_blended)
    draw_bf.rectangle([(50, 40), (320, 75)], fill=(0, 0, 0, 200), outline=s['color'], width=2)
    draw_bf.text((65, 48), "THE HABITAT • LIVE COMEDY", fill=s['color'], font=badge_font)
    draw_bf.text((50, 105), s['title'], fill=(255, 255, 255), font=title_font)
    draw_bf.text((50, 155), s['subtitle'], fill=s['color'], font=info_font)
    draw_bf.text((50, 200), s['tag'], fill=(148, 163, 184), font=info_font)
    draw_bf.text((50, 245), "Location: The Habitat, 1st Flr, Hotel Unicontinental, Khar West, Mumbai", fill=(226, 232, 240), font=info_font)
    draw_bf.text((50, 280), "Tickets from Rs. 399 • Intimate 80-Seat Black Box Comedy Room", fill=(251, 191, 36), font=info_font)
    
    banner_path = f"media/movies/banner_show_{key}.jpg"
    banner_blended.save(banner_path, quality=92)
    print(f"Generated poster and banner for {s['name']}")

print("All posters, banners, and cast avatars created successfully!")
