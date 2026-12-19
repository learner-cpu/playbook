# PlayBook – gaming cafe booking

Online station booking for a gaming cafe, built with Django. It follows the structure of
[CineBook](https://github.com/gayatrijha004-afk/CineBook) (seat holds, Razorpay, QR tickets, offers, staff dashboard),
with seats replaced by gaming stations and shows replaced by one-hour slots.

| CineBook | PlayBook |
|---|---|
| Movie / poster | Game library (text only, no artwork stored) |
| Theatre screen | Zone (PC Arena, Console Lounge, VR Room, Racing Sims) |
| Seat | Station (PC-01, PS5-02, VR-01 ...) with its own hourly rate |
| Show | Day + hour slot |
| Seat hold, 120 s | Slot hold, 120 s (5 min once the guest opens payment) |
| Ticket QR = `Booking.ref` | Same |
| Offers, dashboard, CSV | Same, plus utilisation and busiest hours |
| Celery expiry | Expiry on every page load + optional `expire_holds` command |
| – | Counter check-in page for staff |

## Setup

```
python -m venv venv && source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                    # optional for local use
python manage.py migrate
python manage.py seed_demo                              # 18 stations, 11 games, 2 offers, demo admin (DEBUG only)
python manage.py runserver
```

Open http://localhost:8000. Without `DB_NAME` it uses SQLite. Without Razorpay keys (and with `DEBUG=1`)
the pay page shows a local **test payment** button so you can click through the whole flow.

Demo admin: `admin / Admin@12345` (created by `seed_demo` only when `DEBUG=1`).
Or promote your own account: `python manage.py make_admin <username>`.

## How double-booking is prevented

`BookedSlot` has a database-level unique constraint on `(station, start)` **where active=True**.
`services.hold_slots` locks the stations in id order, then inserts every slot in one transaction;
if any insert collides, the whole hold rolls back (all-or-nothing) and the guest sees "Someone just took one of those slots".
The app never relies on a check-then-insert, so two simultaneous requests cannot both win.

Expired holds keep their rows with `active=False`. If a payment lands after the hold was released,
`confirm_payment` tries to re-activate those rows: success -> confirmed, collision -> `needs_refund`.

## Payments (Razorpay, test mode first)

1. Razorpay Dashboard in **Test Mode** -> Settings -> API Keys -> generate a key.
2. Put `RAZORPAY_KEY_ID` and `RAZORPAY_KEY_SECRET` in `.env`.
3. Webhook (for payments that finish late; local testing needs a tunnel such as ngrok):
   URL `https://<host>/payments/webhook/`, event `payment.captured`, your own secret in `RAZORPAY_WEBHOOK_SECRET`.
4. The server verifies the HMAC signature **and** asks Razorpay for the payment (order, amount, captured) before confirming.
5. Going live: complete KYC, switch to Live keys, set `DEBUG=0` and an https `SITE_URL`.

Cancelling a confirmed booking (up to `CANCEL_BEFORE_HOURS` before the first slot) frees the slots and refunds through Razorpay.
Refunds that failed or `needs_refund` bookings show up under **Refunds due** on the dashboard; the admin action
"Send refund for selected bookings" retries them.

## Staff

- `/dashboard/` revenue by day, hours sold, utilisation %, busiest hours, top stations, zones, offers used, refunds due, CSV export.
- `/staff/checkin/` paste or scan a ticket code at the counter; it rejects wrong-day, cancelled and already-used tickets.
- `/admin/` stations and rates, zones, games, offers, bookings.

## Cafe settings (`.env`)

`CAFE_OPEN_HOUR` / `CAFE_CLOSE_HOUR` (24h, default 11 and 23), `HOLD_SECONDS`, `PAYMENT_WINDOW_SECONDS`,
`MAX_SLOTS_PER_BOOKING`, `BOOKING_WINDOW_DAYS`, `CANCEL_BEFORE_HOURS`.

## Tests

```
python manage.py test booking
```
The 10-simultaneous-guests test only runs on PostgreSQL (set `DB_NAME`); everything else runs on SQLite.

## E-mail

Set `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` (Gmail App Password or Brevo SMTP key), then
`python manage.py test_email you@example.com`. Without credentials e-mails print in the terminal.
Registration, forgot-password and the booking confirmation use it.

## Folder structure

```
config/     settings, urls, wsgi
booking/    models.py  services.py (holds, offers, payments, refunds, check-in)  views.py  dashboard.py  tickets.py  admin.py
            tests.py   management/commands/ seed_demo, expire_holds, make_admin, test_email, bootstrap
templates/ + booking/static/booking/   UI (HTML/CSS/JS)
Dockerfile, docker-compose.yml, render.yaml, Procfile, build.sh, DEPLOY.md
```
