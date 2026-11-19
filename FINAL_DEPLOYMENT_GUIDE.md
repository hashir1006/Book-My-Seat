# BOOKMYSEAT — PRODUCTION DEPLOYMENT & OPERATIONS GUIDE

**Application:** BookMySeat (Movie Ticket Booking Platform)  
**Django Version:** 6.1.2  
**Python Runtime:** Python 3.13+  
**Target Architecture:** Linux (Ubuntu 22.04 LTS / Debian 12 / Docker / Containerized Cloud)  

---

## 1. Architecture Overview

In production, BookMySeat operates as a multi-tier service consisting of:
1. **Reverse Proxy & TLS Termination:** Nginx handling SSL certificates, static/media file serving, and HTTP request routing.
2. **WSGI Application Server:** Gunicorn or Uvicorn running multiple worker processes for Django HTTP requests.
3. **Database Engine:** PostgreSQL 15+ (production recommendation) or SQLite (with WAL mode enabled for low-concurrency deployments).
4. **Message Broker & Cache:** Redis 7+ powering Celery background tasks, session caching, and distributed locks.
5. **Asynchronous Worker:** Celery Worker processing ticket generation, PDF rendering, and transactional email dispatch.
6. **Task Scheduler:** Celery Beat managing periodic seat hold reclamation (`reclaim_expired_holds`) and rolling showtime updates.

---

## 2. Environment Variables Configuration

Copy `.env.example` to `.env` in the project root:

```bash
cp .env.example .env
```

Configure production values:

```ini
# Core Django Settings
DEBUG=False
SECRET_KEY=change-this-to-a-secure-high-entropy-random-string-at-least-50-characters
ALLOWED_HOSTS=bookmyseat.yourdomain.com,www.bookmyseat.yourdomain.com,127.0.0.1

# Database Configuration (PostgreSQL Example)
DATABASE_ENGINE=django.db.backends.postgresql
DATABASE_NAME=bookmyseat_prod
DATABASE_USER=bms_app_user
DATABASE_PASSWORD=strong_database_password
DATABASE_HOST=127.0.0.1
DATABASE_PORT=5432

# Redis & Celery
REDIS_URL=redis://127.0.0.1:6379/0
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0

# Razorpay Payment Gateway Credentials
RAZORPAY_KEY_ID=rzp_live_your_actual_key_id
RAZORPAY_KEY_SECRET=your_actual_live_secret_key
RAZORPAY_WEBHOOK_SECRET=your_actual_webhook_signing_secret

# Email Dispatch (SMTP / Transactional Email Provider)
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.sendgrid.net
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=apikey
EMAIL_HOST_PASSWORD=your_sendgrid_or_ses_api_key
DEFAULT_FROM_EMAIL=BookMySeat <tickets@yourdomain.com>

# Media & Storage Paths
MEDIA_ROOT=/var/www/bookmyseat/media/
STATIC_ROOT=/var/www/bookmyseat/staticfiles/
```

---

## 3. Deployment Step-by-Step Procedure

### Step 1: System Dependencies & Python Virtualenv
```bash
sudo apt update && sudo apt install -y python3-pip python3-venv nginx redis-server libpq-dev
cd /var/www/bookmyseat
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip setuptools wheel
pip install -r requirements.txt
```

### Step 2: Database Migration & Seeding
```bash
python manage.py migrate --noinput
```

### Step 3: Collect Static Files
```bash
python manage.py collectstatic --noinput
```

### Step 4: System Permission Hardening
```bash
sudo chown -R www-data:www-data /var/www/bookmyseat/media/
sudo chmod -R 755 /var/www/bookmyseat/media/
```

---

## 4. Systemd Service Configurations

### Gunicorn Service (`/etc/systemd/system/bookmyseat.service`)
```ini
[Unit]
Description=BookMySeat Gunicorn Web Service
After=network.target

[Service]
User=www-data
Group=www-data
WorkingDirectory=/var/www/bookmyseat
EnvironmentFile=/var/www/bookmyseat/.env
ExecStart=/var/www/bookmyseat/venv/bin/gunicorn \
    --workers 4 \
    --threads 2 \
    --bind 127.0.0.1:8000 \
    --access-logfile /var/log/bookmyseat/gunicorn-access.log \
    --error-logfile /var/log/bookmyseat/gunicorn-error.log \
    bookmyseat.wsgi:application

Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

### Celery Worker Service (`/etc/systemd/system/bookmyseat-celery.service`)
```ini
[Unit]
Description=BookMySeat Celery Worker
After=network.target redis-server.service

[Service]
User=www-data
Group=www-data
WorkingDirectory=/var/www/bookmyseat
EnvironmentFile=/var/www/bookmyseat/.env
ExecStart=/var/www/bookmyseat/venv/bin/celery \
    -A bookmyseat worker \
    --loglevel=INFO \
    --concurrency=4 \
    --logfile=/var/log/bookmyseat/celery-worker.log

Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

### Celery Beat Scheduler (`/etc/systemd/system/bookmyseat-beat.service`)
```ini
[Unit]
Description=BookMySeat Celery Beat Periodic Scheduler
After=network.target redis-server.service

[Service]
User=www-data
Group=www-data
WorkingDirectory=/var/www/bookmyseat
EnvironmentFile=/var/www/bookmyseat/.env
ExecStart=/var/www/bookmyseat/venv/bin/celery \
    -A bookmyseat beat \
    --loglevel=INFO \
    --logfile=/var/log/bookmyseat/celery-beat.log

Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

---

## 5. Nginx Reverse Proxy & SSL Configuration

```nginx
server {
    listen 80;
    server_name bookmyseat.yourdomain.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name bookmyseat.yourdomain.com;

    ssl_certificate /etc/letsencrypt/live/bookmyseat.yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/bookmyseat.yourdomain.com/privkey.pem;

    client_max_body_size 10M;

    # Static assets
    location /static/ {
        alias /var/www/bookmyseat/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, max-age=2592000, immutable";
    }

    # Media uploads
    location /media/ {
        alias /var/www/bookmyseat/media/;
        expires 7d;
        add_header Cache-Control "public, max-age=604800";
    }

    # Application Proxy
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 60s;
        proxy_read_timeout 60s;
    }
}
```

---

## 6. Maintenance & Backup Strategy

1. **Database Backups:** Daily automated backups via `pg_dump` with 30-day retention.
2. **Media Storage:** Sync `/media/` to an S3-compatible cloud object store using `rclone` or AWS CLI daily.
3. **Seat Hold Reclamation:** Celery Beat executes `reclaim_expired_holds` every 2 minutes to ensure abandoned seats do not remain locked indefinitely.
4. **Email Queue Monitoring:** Run `python manage.py retry_ticket_emails` via cron or Celery Beat to guarantee 100% email delivery fidelity.

