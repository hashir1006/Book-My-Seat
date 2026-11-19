# Book-My-Seat 🎟️

A full-stack cinema ticketing and theater management platform built with **Django**, inspired by BookMyShow. Features real-time seat reservation with interactive SVG seat maps, Razorpay checkout, encrypted QR-coded e-tickets, automated Brevo SMTP email dispatch, and a dual-tier administration suite with role-based access control (RBAC).

---

## 🌟 Key Features

### 🎬 Patron Experience (Public Portal)
- **Cinematic Homepage**: Dynamic hero banner carousel with automated slide rotation, fallback recommendation algorithms, and emergency controls.
- **Movie Catalog & Discovery**: Filter by language, genre, age certification, and format (IMAX 3D, 4DX, Dolby Atmos). Integrated YouTube trailer player with fallback embeds.
- **Interactive Seat Studio**: Visual seat layout engine distinguishing Standard, Premium, and VIP tiers with live reservation countdowns and automatic seat hold release.
- **Payment Processing**: Integrated with Razorpay test checkout, automatic signature verification, webhooks, and idempotent transaction tracking.
- **Digital E-Tickets**: Secure admission tickets generated with encrypted QR entrance codes, downloadable passbook summaries, and check-in status verification.
- **Customer Profiles**: Avatar customization, booking history, and 6-digit OTP email verification via Brevo SMTP with attempt rate limiting.

### 📊 Cinema Command Admin Panel (`/admin-panel/`)
- **Operational Dashboard**: Revenue telemetry, daily occupancy percentages, peak booking hours, and CSV financial exports.
- **Screen & Theater Manager**: Multi-screen theater management, custom seating layout designer, and location coordination.
- **Show Scheduling**: Multi-day scheduling engine with automated conflict prevention and buffer duration management.
- **Booking & Refund Operations**: One-click booking cancellations, automated seat release, and gateway refund requests.
- **Content Moderation**: Review flagging, dispute resolution, and Verified Viewer badge verification for confirmed attendees.

### 🛡️ Django Administration (`/admin/`)
- **Strict Role-Based Access Control (RBAC)**:
  - `SUPER_ADMIN`: Master system privileges across both Django Admin and Cinema Command.
  - `CINEMA_MANAGER`: Theaters, screens, seats, and show schedule operations.
  - `MOVIE_MANAGER`: Movies, genres, languages, cast, and promotional banners.
  - `CONTENT_MODERATOR`: Patron reviews, community dispute reports, and user profiles.
  - `VIEW_ONLY_STAFF`: Read-only audit and compliance monitoring.
- **Human Verification Security**: Mandatory 12-character randomly generated string verification step before executing account deletions.
- **Seamless Portal Switching**: Header navigation linking directly between Django Admin, Cinema Command, and the Public Website.

---

## 🛠️ Technology Stack

| Layer | Technologies |
|---|---|
| **Backend** | Python 3.10+, Django 4.2+ / 6.1 |
| **Database** | SQLite (Development) / PostgreSQL (Production-ready via `dj-database-url`) |
| **Frontend** | HTML5, CSS3 (Modern OLED Dark Theme), Vanilla JavaScript, Bootstrap 5 Icons |
| **Payment Gateway** | Razorpay SDK |
| **Task Queue & Cache** | Celery & Redis |
| **Email Gateway** | Brevo Transactional SMTP |
| **QR & Documents** | Python `qrcode`, `reportlab`, `Pillow` |

---

## 🚀 Getting Started

### 1. Clone the Repository
```bash
git clone https://github.com/hashir1006/Book-My-Seat.git
cd Book-My-Seat
```

### 2. Set Up Virtual Environment
```bash
python -m venv venv
# On Windows:
venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate
```

### 3. Install Dependencies
```bash
pip install -r requirements.txt
```

### 4. Configure Environment Variables
Copy `.env.example` to `.env`:
```bash
cp .env.example .env
```
Open `.env` and fill in your configuration:
- `SECRET_KEY`: Your Django secret key.
- `DEBUG`: Set to `True` for development.
- `RAZORPAY_KEY_ID` & `RAZORPAY_KEY_SECRET`: Your Razorpay test credentials.
- `EMAIL_HOST_USER` & `EMAIL_HOST_PASSWORD`: Your Brevo SMTP credentials.

### 5. Run Database Migrations
```bash
python manage.py migrate
```

### 6. Start the Development Server
```bash
python manage.py runserver
```
Visit the portals in your browser:
- **Public Portal**: [http://127.0.0.1:8000/](http://127.0.0.1:8000/)
- **Cinema Command Panel**: [http://127.0.0.1:8000/admin-panel/](http://127.0.0.1:8000/admin-panel/)
- **Django Administration**: [http://127.0.0.1:8000/admin/](http://127.0.0.1:8000/admin/)

---

## 🧪 Testing

Run the test suite:
```bash
python manage.py test users.tests
python manage.py test movies.tests
```

---

## 📄 License
This project is open-source and available under the MIT License.
