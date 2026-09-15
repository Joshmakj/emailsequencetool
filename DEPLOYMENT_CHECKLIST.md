# Production Deployment Checklist

Use this checklist to ensure your production deployment is secure and properly configured.

## Pre-Deployment

- [ ] Review and test all code changes locally
- [ ] Run test suite: `python manage.py test`
- [ ] Check for database migrations: `python manage.py makemigrations --check`
- [ ] Collect static files locally: `python manage.py collectstatic --dry-run`
- [ ] Review security settings in settings.py
- [ ] Generate SECRET_KEY: `python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())'`
- [ ] Test email configuration with a test message
- [ ] Verify database backups are working
- [ ] Set up monitoring and alerting

## Environment Configuration

- [ ] Create .env.production from .env.example
- [ ] Set DEBUG=false
- [ ] Configure ALLOWED_HOSTS with production domain(s)
- [ ] Set SECURE_SSL_REDIRECT=true
- [ ] Configure EMAIL settings (SendGrid/Resend)
- [ ] Set CSRF_TRUSTED_ORIGINS to production domain
- [ ] Configure ADMINS email for error notifications
- [ ] Set APP_API_WRITE_KEY if using API access
- [ ] Configure all webhook keys (BOUNCE_WEBHOOK_KEY, REPLY_WEBHOOK_KEY)
- [ ] Set SITE_BASE_URL to production domain

## Database

- [ ] Create PostgreSQL database
- [ ] Create database user with limited privileges
- [ ] Run migrations: `python manage.py migrate`
- [ ] Verify database connection
- [ ] Set up automated backups
- [ ] Test restore from backup
- [ ] Create superuser: `python manage.py createsuperuser`

## Application Server

- [ ] Install dependencies: `pip install -r requirements.txt`
- [ ] Collect static files: `python manage.py collectstatic --noinput --clear`
- [ ] Create logs directory
- [ ] Set up Gunicorn systemd service
- [ ] Start and test Gunicorn
- [ ] Enable Gunicorn autostart
- [ ] Configure log rotation

## Web Server

- [ ] Configure Nginx as reverse proxy
- [ ] Set up SSL certificate (Let's Encrypt)
- [ ] Configure HTTPS redirect
- [ ] Test HTTPS connection and certificate validity
- [ ] Set up caching headers for static files
- [ ] Test Nginx configuration: `nginx -t`
- [ ] Restart Nginx

## Background Processing

- [ ] Set AUTO_SEQUENCE_TICK_ON_REQUEST=false
- [ ] Set up tick worker systemd service
- [ ] Start and test tick worker
- [ ] Enable tick worker autostart
- [ ] Monitor tick worker logs

## Security

- [ ] Verify DEBUG=false
- [ ] Check SECURE_SSL_REDIRECT=true
- [ ] Confirm ALLOWED_HOSTS is restrictive
- [ ] Verify CSRF_COOKIE_SECURE=true
- [ ] Confirm SESSION_COOKIE_SECURE=true
- [ ] Review SECURE_HSTS_SECONDS setting
- [ ] Check firewall rules (allow 80, 443; restrict 5432, 8000, etc.)
- [ ] Disable root login on server
- [ ] Set up SSH key authentication
- [ ] Configure fail2ban or similar
- [ ] Review and configure security headers in Nginx

## Monitoring & Logging

- [ ] Verify application logs are being written
- [ ] Check error log for any startup issues
- [ ] Test log rotation is working
- [ ] Set up log aggregation (optional but recommended)
- [ ] Configure email alerts for critical errors
- [ ] Set up uptime monitoring
- [ ] Test error notification email is working

## Testing

- [ ] Test login functionality
- [ ] Test contact creation
- [ ] Test email template creation
- [ ] Test email sending (using test email)
- [ ] Test sequence creation and launch
- [ ] Verify webhook functionality (if applicable)
- [ ] Test admin interface access
- [ ] Check static files are loading correctly
- [ ] Verify API endpoints are working (if API is used)

## Post-Deployment

- [ ] Monitor error logs for 24 hours
- [ ] Check application performance
- [ ] Verify all background tasks are running
- [ ] Test failover and recovery procedures
- [ ] Document any custom configurations
- [ ] Create runbook for common issues
- [ ] Schedule regular security updates
- [ ] Plan backup and disaster recovery drills

## Performance

- [ ] Monitor CPU and memory usage
- [ ] Check database query performance
- [ ] Review Gunicorn worker utilization
- [ ] Test under expected load conditions
- [ ] Configure CDN for static assets (optional)
- [ ] Consider enabling caching middleware
- [ ] Monitor response times

## Ongoing Maintenance

- [ ] Check system updates monthly
- [ ] Review dependency updates quarterly
- [ ] Perform security audits quarterly
- [ ] Test backup/restore process monthly
- [ ] Review logs for anomalies weekly
- [ ] Monitor SSL certificate expiration (set reminder 30 days before)
- [ ] Update Django and dependencies regularly

## Emergency Procedures

- [ ] Document how to rollback to previous version
- [ ] Have recovery procedure for database corruption
- [ ] Know how to scale quickly if needed
- [ ] Have off-site backup of source code
- [ ] Document admin contact information
- [ ] Create incident response plan

---

**Deployment Date:** _______
**Deployed By:** _______
**Production URL:** _______
**Notes:** 
