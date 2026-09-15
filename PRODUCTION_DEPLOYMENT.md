# Production Deployment Guide

This guide covers deploying Falayn Email Tool to a production environment.

## Prerequisites

- Python 3.9+
- PostgreSQL 12+
- Gunicorn or similar WSGI server
- Nginx or Apache for reverse proxy
- SSL certificate (Let's Encrypt recommended)
- SendGrid or Resend account for email delivery

## Step 1: Environment Setup

1. **Create production environment file**:
   ```bash
   cp .env.example .env.production
   ```

2. **Update .env.production with production values**:
   - Generate a secure `DJANGO_SECRET_KEY`:
     ```bash
     python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())'
     ```
   - Set database credentials
   - Configure email provider
   - Set ALLOWED_HOSTS to your domain(s)
   - Configure CSRF_TRUSTED_ORIGINS

## Step 2: Database Setup

1. **Create PostgreSQL database and user**:
   ```sql
   CREATE DATABASE falayn_production;
   CREATE USER falayn_user WITH PASSWORD 'your-secure-password';
   ALTER ROLE falayn_user SET client_encoding TO 'utf8';
   ALTER ROLE falayn_user SET default_transaction_isolation TO 'read committed';
   ALTER ROLE falayn_user SET default_transaction_deferrable TO on;
   ALTER ROLE falayn_user SET timezone TO 'UTC';
   GRANT ALL PRIVILEGES ON DATABASE falayn_production TO falayn_user;
   ```

2. **Run migrations**:
   ```bash
   export DJANGO_SETTINGS_MODULE=falayn_site.settings
   export ENV_FILE=.env.production
   python manage.py migrate
   ```

3. **Collect static files**:
   ```bash
   python manage.py collectstatic --noinput
   ```

## Step 3: Gunicorn Setup

1. **Create gunicorn systemd service** (`/etc/systemd/system/falayn.service`):
   ```ini
   [Unit]
   Description=Falayn Email Tool
   After=network.target postgresql.service

   [Service]
   User=www-data
   Group=www-data
   WorkingDirectory=/path/to/falaynemailtool
   EnvironmentFile=/path/to/falaynemailtool/.env.production
   ExecStart=/path/to/venv/bin/gunicorn \
       --workers 4 \
       --worker-class sync \
       --bind unix:/run/falayn.sock \
       --timeout 300 \
       --access-logfile /var/log/falayn/access.log \
       --error-logfile /var/log/falayn/error.log \
       falayn_site.wsgi:application

   [Install]
   WantedBy=multi-user.target
   ```

2. **Create log directory**:
   ```bash
   sudo mkdir -p /var/log/falayn
   sudo chown www-data:www-data /var/log/falayn
   ```

3. **Start Gunicorn**:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl start falayn
   sudo systemctl enable falayn
   ```

## Step 4: Nginx Configuration

Create `/etc/nginx/sites-available/falayn`:
```nginx
upstream falayn_app {
    server unix:/run/falayn.sock fail_timeout=0;
}

server {
    listen 80;
    server_name yourdomain.com www.yourdomain.com;
    
    # Redirect to HTTPS
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name yourdomain.com www.yourdomain.com;

    # SSL Certificate (Let's Encrypt)
    ssl_certificate /etc/letsencrypt/live/yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/yourdomain.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_ciphers HIGH:!aNULL:!MD5;

    # Static files
    location /static/ {
        alias /path/to/falaynemailtool/staticfiles/;
        expires 30d;
        add_header Cache-Control "public, immutable";
    }

    # Media files
    location /media/ {
        alias /path/to/falaynemailtool/media/;
        expires 7d;
    }

    # Proxy requests to Gunicorn
    location / {
        proxy_pass http://falayn_app;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_redirect off;
        
        # Timeouts
        proxy_connect_timeout 300s;
        proxy_send_timeout 300s;
        proxy_read_timeout 300s;
    }
}
```

Enable the site:
```bash
sudo ln -s /etc/nginx/sites-available/falayn /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```

## Step 5: SSL Certificate (Let's Encrypt)

```bash
sudo apt-get install certbot python3-certbot-nginx
sudo certbot certbot --nginx -d yourdomain.com -d www.yourdomain.com
sudo certbot renew --dry-run
```

## Step 6: Sequence Processing Setup

For background sequence processing, set up a worker process:

```bash
# In production .env
AUTO_SEQUENCE_TICK_ON_REQUEST=false

# Create systemd service for tick worker
# /etc/systemd/system/falayn-tick-worker.service
[Unit]
Description=Falayn Sequence Tick Worker
After=network.target postgresql.service

[Service]
User=www-data
Group=www-data
WorkingDirectory=/path/to/falaynemailtool
EnvironmentFile=/path/to/falaynemailtool/.env.production
ExecStart=/path/to/venv/bin/python manage.py run_tick_worker
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

## Step 7: Monitoring & Logs

Monitor logs:
```bash
sudo tail -f /var/log/falayn/access.log
sudo tail -f /var/log/falayn/error.log
sudo journalctl -u falayn -f
```

## Step 8: Backup Strategy

Set up automated PostgreSQL backups:
```bash
# Daily backup script
0 2 * * * pg_dump -U falayn_user falayn_production | gzip > /backups/falayn_$(date +\%Y\%m\%d).sql.gz
```

## Maintenance Tasks

### Update static files after deployment:
```bash
python manage.py collectstatic --noinput --clear
```

### Create superuser:
```bash
python manage.py createsuperuser
```

### Run database migrations:
```bash
python manage.py migrate
```

## Security Checklist

- [ ] Set `DEBUG = False` in production
- [ ] Use a strong `DJANGO_SECRET_KEY`
- [ ] Configure HTTPS with valid SSL certificate
- [ ] Set `SECURE_SSL_REDIRECT = true`
- [ ] Configure `ALLOWED_HOSTS` properly
- [ ] Set up CSRF protection with `CSRF_TRUSTED_ORIGINS`
- [ ] Use PostgreSQL instead of SQLite
- [ ] Configure strong email API credentials
- [ ] Set up regular backups
- [ ] Configure firewall rules
- [ ] Monitor error logs regularly
- [ ] Set up rate limiting on API endpoints
- [ ] Keep dependencies updated
- [ ] Use environment variables for sensitive data

## Troubleshooting

### Gunicorn won't start
```bash
journalctl -u falayn -n 50 --no-pager
```

### Database connection issues
```bash
psql -h your-db-host -U falayn_user -d falayn_production
```

### Static files not loading
```bash
python manage.py collectstatic --noinput --clear
sudo systemctl restart nginx
```

### Email not sending
- Check EMAIL_HOST, EMAIL_PORT, EMAIL_HOST_PASSWORD
- Verify SMTP credentials with your provider
- Check firewall allows outbound SMTP connections
- Review Django logs for SMTP errors

## Performance Tuning

- Increase Gunicorn workers: `--workers 4` (CPU count * 2 + 1)
- Configure PostgreSQL connection pooling (pgBouncer)
- Enable caching for static assets
- Set up CDN for static files
- Configure database indexes for frequently queried fields
- Monitor and optimize slow queries

## Additional Resources

- Django Security: https://docs.djangoproject.com/en/stable/topics/security/
- Gunicorn Deployment: https://docs.gunicorn.org/en/latest/deploy.html
- PostgreSQL Backups: https://www.postgresql.org/docs/current/backup.html
