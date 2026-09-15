# Production Operations Guide

Quick reference guide for managing the Falayn Email Tool in production.

## Starting & Stopping Services

### Start all services
```bash
sudo systemctl start falayn
sudo systemctl start falayn-tick-worker
sudo systemctl start nginx
```

### Stop all services
```bash
sudo systemctl stop falayn
sudo systemctl stop falayn-tick-worker
sudo systemctl stop nginx
```

### Restart all services
```bash
sudo systemctl restart falayn
sudo systemctl restart falayn-tick-worker
sudo systemctl restart nginx
```

### Check service status
```bash
sudo systemctl status falayn
sudo systemctl status falayn-tick-worker
sudo systemctl status nginx
```

## Monitoring

### View application logs
```bash
sudo tail -f /var/log/falayn/error.log
sudo tail -f /var/log/falayn/access.log
```

### View system logs
```bash
sudo journalctl -u falayn -f
sudo journalctl -u falayn-tick-worker -f
```

### Check system resources
```bash
top                    # CPU and memory usage
df -h                  # Disk space
ps aux | grep gunicorn # Running processes
```

## Database Management

### Database backup
```bash
pg_dump -U falayn_user falayn_production | gzip > /backups/falayn_backup_$(date +%Y%m%d_%H%M%S).sql.gz
```

### Database restore
```bash
gunzip < /backups/falayn_backup_YYYYMMDD_HHMMSS.sql.gz | psql -U falayn_user falayn_production
```

### Connect to database
```bash
psql -h localhost -U falayn_user -d falayn_production
```

### Common database queries
```sql
-- Check total contacts
SELECT COUNT(*) FROM dashboard_contact;

-- Check failed email sends
SELECT COUNT(*) FROM dashboard_outboundemail WHERE is_failed = TRUE;

-- Check active sequences
SELECT COUNT(*) FROM dashboard_emailsequencecampaign WHERE status = 'active';

-- Check recent errors
SELECT * FROM dashboard_outboundemail WHERE is_failed = TRUE ORDER BY created_at DESC LIMIT 10;
```

## Deployments

### Deploy new code
```bash
# 1. Pull latest code
cd /path/to/falaynemailtool
git pull origin main

# 2. Install new dependencies (if any)
pip install -r requirements.txt

# 3. Run migrations
python manage.py migrate

# 4. Collect static files
python manage.py collectstatic --noinput --clear

# 5. Restart application
sudo systemctl restart falayn

# 6. Monitor logs for errors
sudo tail -f /var/log/falayn/error.log
```

### Rollback previous deployment
```bash
# 1. Revert code
git revert <commit-hash>
cd /path/to/falaynemailtool

# 2. Run migrations (may need to reverse them)
python manage.py migrate dashboard 0XXX  # reverse to previous migration

# 3. Collect static files
python manage.py collectstatic --noinput --clear

# 4. Restart application
sudo systemctl restart falayn

# 5. Verify everything is working
curl https://yourdomain.com
```

## Common Troubleshooting

### Application won't start
1. Check logs: `sudo journalctl -u falayn -n 50 --no-pager`
2. Verify environment variables: `env | grep DJANGO`
3. Check database connection: `psql -h localhost -U falayn_user -d falayn_production`
4. Check static files: `python manage.py collectstatic --noinput`

### High CPU/Memory usage
1. Check running processes: `top`
2. Increase Gunicorn workers if needed (edit service file)
3. Check for long-running queries: Enable slow query logging in PostgreSQL
4. Review application logs for errors

### Database connection errors
1. Verify PostgreSQL is running: `sudo systemctl status postgresql`
2. Check database credentials in .env.production
3. Verify firewall allows connection: `telnet localhost 5432`
4. Check database logs: `sudo tail -f /var/log/postgresql/postgresql.log`

### Email not sending
1. Check EMAIL_HOST_PASSWORD is correct
2. Test SMTP connection: `telnet smtp.sendgrid.net 587`
3. Review email logs in Django logs
4. Check SendGrid API key is valid
5. Verify ALLOWED_EMAILS are whitelisted (if using sandbox mode)

### Static files not loading
1. Collect static files: `python manage.py collectstatic --noinput --clear`
2. Restart Nginx: `sudo systemctl restart nginx`
3. Check file permissions: `ls -la /path/to/staticfiles/`
4. Clear browser cache (Ctrl+Shift+Delete)

### SSL certificate expired
1. Renew certificate: `sudo certbot renew`
2. Restart Nginx: `sudo systemctl restart nginx`
3. Verify certificate: `sudo certbot certificates`

## Performance Tuning

### Increase Gunicorn workers (for high traffic)
Edit `/etc/systemd/system/falayn.service`:
```ini
ExecStart=/path/to/venv/bin/gunicorn \
    --workers 8 \
    --worker-class sync \
    --bind unix:/run/falayn.sock \
    ...
```

Then restart:
```bash
sudo systemctl daemon-reload
sudo systemctl restart falayn
```

### Enable PostgreSQL connection pooling (pgBouncer)
```bash
sudo apt-get install pgbouncer
# Edit /etc/pgbouncer/pgbouncer.ini
sudo systemctl start pgbouncer
sudo systemctl enable pgbouncer
```

### Configure Nginx caching
Add to your Nginx config:
```nginx
proxy_cache_path /var/cache/nginx levels=1:2 keys_zone=my_cache:10m;
proxy_cache my_cache;
proxy_cache_valid 200 60m;
```

## Security Maintenance

### Update system packages
```bash
sudo apt-get update
sudo apt-get upgrade
sudo apt-get autoremove
```

### Update Python packages
```bash
pip list --outdated
pip install --upgrade <package-name>
```

### Rotate logs
```bash
sudo logrotate -f /etc/logrotate.d/falayn
```

### Check security headers
```bash
curl -I https://yourdomain.com
# Look for: Strict-Transport-Security, X-Frame-Options, X-Content-Type-Options
```

## Admin Tasks

### Create superuser
```bash
python manage.py createsuperuser
```

### Access Django admin
Navigate to: `https://yourdomain.com/admin`

### Run custom Django commands
```bash
python manage.py <command-name>
```

### Dump database data
```bash
python manage.py dumpdata > /backups/data_backup.json
```

### Load database data
```bash
python manage.py loaddata /backups/data_backup.json
```

## Monitoring Dashboard

Set up Prometheus + Grafana for better monitoring (optional but recommended):
- Monitor application metrics
- Set up alerts for errors and performance issues
- Create custom dashboards for key metrics

## Scheduled Tasks

### Automated backups (via cron)
```bash
# Daily backup at 2 AM
0 2 * * * /path/to/backup_script.sh

# Weekly backup at Sunday 3 AM
0 3 * * 0 /path/to/backup_script.sh
```

### Log rotation
Typically configured in `/etc/logrotate.d/falayn`:
```
/var/log/falayn/*.log {
    daily
    missingok
    rotate 14
    compress
    notifempty
    create 0640 www-data www-data
    sharedscripts
    postrotate
        sudo systemctl reload falayn > /dev/null 2>&1 || true
    endscript
}
```

## Emergency Contacts

- Primary Admin: [contact info]
- Database Admin: [contact info]
- Infrastructure: [contact info]
- On-call rotation: [link to schedule]

## Related Documentation

- [Production Deployment Guide](./PRODUCTION_DEPLOYMENT.md)
- [Deployment Checklist](./DEPLOYMENT_CHECKLIST.md)
- [Django Security](https://docs.djangoproject.com/en/stable/topics/security/)
- [Gunicorn Documentation](https://docs.gunicorn.org/)
- [PostgreSQL Documentation](https://www.postgresql.org/docs/)
