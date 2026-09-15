## Production Hardening Checklist

### 1) Background scheduler
- One-shot tick: `python manage.py run_sequence_tick`
- Continuous worker: `python manage.py run_tick_worker --interval 60`
- Retry failed queue items: `python manage.py retry_failed_sequence_queue --limit 500`
- Windows Task Scheduler helper:
  - Run PowerShell as Administrator
  - Execute: `.\scripts\register_tick_worker_task.ps1`

### 2) Security env vars
Set these in `.env` for production:

```env
REQUIRE_LOGIN_FOR_APP=true
APP_API_WRITE_KEY=replace_with_long_random_secret
BOUNCE_WEBHOOK_KEY=replace_with_webhook_secret
REPLY_WEBHOOK_KEY=replace_with_webhook_secret
TRACKING_LINK_TTL_SECONDS=2592000
SITE_BASE_URL=https://your-domain.com

# Delivery transport
EMAIL_TRANSPORT=api
EMAIL_API_PROVIDER=sendgrid
EMAIL_API_KEY=replace_with_provider_api_key
# Optional provider endpoints
SENDGRID_API_URL=https://api.sendgrid.com/v3/mail/send
RESEND_API_URL=https://api.resend.com/emails

# Queue retry policy
DELIVERY_MAX_RETRIES=3
DELIVERY_RETRY_DELAY_SECONDS=120
```

If you still need SMTP fallback:

```env
EMAIL_TRANSPORT=smtp
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=true
EMAIL_HOST_USER=your_user
EMAIL_HOST_PASSWORD=your_app_password
```

### 3) Tracking endpoints
- Open tracking pixel: `/mail/track/open/?t=...`
- Click tracking redirect: `/mail/track/click/?t=...`
- Reply webhook (provider -> app): `/mail/webhooks/reply/`
- Bounce webhook (provider -> app): `/mail/webhooks/bounce/`

### 4) Required webhook header
For reply/bounce webhooks, include:

`X-Webhook-Key: <REPLY_WEBHOOK_KEY or BOUNCE_WEBHOOK_KEY>`

### 5) DNS deliverability (domain auth)
Use a sending domain that you control, not a free Gmail address, for outbound sequence mail.
Set these DNS records at your domain provider using values from your email provider dashboard:
- SPF TXT record: authorize your sending provider(s)
- DKIM records: add provider-issued public keys
- DMARC TXT record: monitor first, then enforce

Example DNS records for a provider-based setup:

- SPF (replace example.com and providers as needed):
  `v=spf1 include:_spf.google.com include:sendgrid.net include:spf.resend.com -all`
- DMARC monitor mode:
  `v=DMARC1; p=none; rua=mailto:dmarc@your-domain.com; fo=1`
- DMARC enforce mode (after verification):
  `v=DMARC1; p=quarantine; rua=mailto:dmarc@your-domain.com; fo=1`

DKIM records differ by provider, but the provider dashboard will give you the exact TXT/CNAME entries.

### 6) Use a reputable API provider
Prefer API transport over Gmail SMTP for bulk / sequence sending.
Set these values in `.env` for production:

```env
EMAIL_TRANSPORT=api
EMAIL_API_PROVIDER=sendgrid
EMAIL_API_KEY=replace_with_provider_api_key
```

Or for Resend:

```env
EMAIL_TRANSPORT=api
EMAIL_API_PROVIDER=resend
EMAIL_API_KEY=replace_with_provider_api_key
```

### 7) List-Unsubscribe header and footer
The app already adds a `List-Unsubscribe` header when unsubscribe is enabled. Ensure every sequence email includes a visible
unsubscribe link in the footer and optionally a `mailto:` unsubscribe option.

### 8) Sending best practices
- Avoid spammy subject lines and all-caps language.
- Avoid image-heavy or promotional-only HTML.
- Keep a plain-text alternative and reasonable HTML/text balance.
- Warm up sending volume gradually and keep daily limits low at first.
- Monitor bounces and unsubscribe complaints.

After monitoring, enforce gradually (`quarantine` then `reject`) once aligned.
