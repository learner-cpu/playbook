# Deploying PlayBook

## Easiest: Render (about 10 minutes)

1. Put this folder on GitHub (new repo, upload or `git push`). `.env` is git-ignored, so no secrets go up.
2. On render.com: **New + > Blueprint**, pick the repo. Render reads `render.yaml` and creates the web service and the Postgres database.
3. When asked, type values for:
   - `ADMIN_USERNAME` and `ADMIN_PASSWORD`: your owner login (created automatically on first start)
   - the three `RAZORPAY_*` values: leave blank for now
4. Wait for the first deploy. Your site is at `https://<name>.onrender.com`. Log in at `/admin/` with the admin details from step 3.
5. In `/admin/`: edit stations, rates, games and offers (starter data is added automatically the first time).
6. Opening hours and rules are environment variables on the service (`CAFE_OPEN_HOUR`, `CAFE_CLOSE_HOUR`, `CAFE_NAME`, ...); see `.env.example`.

Hostname, HTTPS and the database are configured automatically from `RENDER_EXTERNAL_HOSTNAME` and `DATABASE_URL`.
Free plans can sleep when idle or expire, so check Render's current plan limits and use a paid plan for a real cafe.
If you use your own domain, add it to `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` (with `https://`) and `SITE_URL`.

## Railway / Heroku-style hosts
`Procfile` is included. Add a PostgreSQL database (it provides `DATABASE_URL`), then set `DEBUG=0`, `SECRET_KEY`,
`ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL`, `ADMIN_USERNAME`, `ADMIN_PASSWORD`.
Build: `./build.sh`. Start: the Procfile line.

## Docker / VPS
```
cp .env.example .env     # DEBUG=0, SECRET_KEY, ALLOWED_HOSTS, SITE_URL, CSRF_TRUSTED_ORIGINS, ADMIN_*, RAZORPAY_*, EMAIL_*
docker compose up --build
```
The container runs migrate + bootstrap on every start. Put nginx/Caddy with HTTPS in front.

## Going live with payments
1. Razorpay Dashboard in **Test Mode**: create keys, set `RAZORPAY_KEY_ID` / `RAZORPAY_KEY_SECRET`, redeploy, make a test booking.
2. Webhook: Settings > Webhooks > URL `https://<your-site>/payments/webhook/`, event `payment.captured`, your own secret -> `RAZORPAY_WEBHOOK_SECRET`.
3. Complete KYC, switch to Live Mode, replace the keys and the webhook.

## E-mail (tickets and password reset)
Set `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD` (Gmail App Password or Brevo SMTP key) and `DEFAULT_FROM_EMAIL`.
Check it with `python manage.py test_email you@example.com`.

## Before opening to guests
- [ ] Test booking end to end with Razorpay test keys, including a failed payment
- [ ] Let a hold expire and pay late: it should confirm or show "needs refund" (never double-book)
- [ ] Cancel a booking more than 2 hours ahead: slot returns to the grid, refund appears on the dashboard
- [ ] Scan a ticket at /staff/checkin/ twice: the second scan must be rejected
- [ ] Real stations, rates, opening hours and games set
- [ ] `python manage.py check --deploy` with production env vars (only the optional HSTS subdomain/preload notes remain; enable those only once every subdomain is https)
