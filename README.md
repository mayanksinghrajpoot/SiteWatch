# Smart Real-Time Monitoring and Inspection App

Sitewatch is a phone-friendly Django site for facility rounds. Inspectors submit checklists and photos. Supervisors watch machine status and alerts. The dashboard refreshes itself every 5 seconds by polling `/api/live-status/`.

## Setup

Python 3.10 or newer is required. If `python3` is older, use `python3.12`.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

Open http://127.0.0.1:8000/

## Demo logins

These three accounts are loaded on the Neon database for this folder. `seed_demo` resets their passwords, so do not run it again unless you mean to.

Password for each account: `demo1234`

| Username | Password | Role | Name | What they can do |
| --- | --- | --- | --- | --- |
| inspector | demo1234 | Inspector | Meera | Run checks and upload a photo |
| supervisor | demo1234 | Supervisor | Ravi | Watch the live dashboard and acknowledge alerts |
| admin | demo1234 | Admin | Asha | Add sites, machines, and checklist items, plus Django admin |

Demo data on Neon: North Plant (boiler B-12, conveyor C-4, air handler AHU-2) and Riverside Depot (forklift FL-9, pump P-3). Pump P-3 has one open critical alert. The forklift uses its own checklist. Sign in at http://127.0.0.1:8000/

## What to try

1. Sign in as `inspector` and open Inspect.
2. Choose a machine, fail a line marked Critical, attach a photo, and submit.
3. Sign in as `supervisor`. Within a few seconds the dashboard counts and the new alert update without a reload.
4. Acknowledge the alert. Sign in as `admin` to add a site or a checklist line, or use `/admin/`.

## Deploy

Do not run `seed_demo` on a live database. Create real users instead.

Copy `.env.example` to `.env`. Turn debug off (`DJANGO_DEBUG=0`), set a long `DJANGO_SECRET_KEY`, and list the real host in `DJANGO_ALLOWED_HOSTS`. Leave `DJANGO_SECURE_SSL=0` until a proxy terminates HTTPS. Set it to `1` then, which also turns on secure cookies, the SSL redirect, and HSTS. Put the Neon URL in `DATABASE_URL`, or leave it empty to use SQLite.

Uploaded photos stay in `media/`. The app serves them at `/media/` for a signed-in user who can see that site, including when debug is off. No separate file server is required. Keep that folder on a volume so a restart does not drop the files.

### Docker

```bash
docker compose up --build
```

Open http://127.0.0.1:8000/

Compose stores photos in the `sitewatch-media` volume and, when `DATABASE_URL` is empty, the SQLite file in `sitewatch-data`. Postgres starts two Gunicorn workers. SQLite starts one, so the file does not lock. Set `WEB_CONCURRENCY` to override that. Create the first admin with:

```bash
docker compose exec web python manage.py createsuperuser
```

In Django admin, set that user's profile role to Admin. After that, invite inspectors and supervisors from Manage. Set `EMAIL_HOST` so those invites and critical-alert emails leave the console.

### Without Docker

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000}
```

The Procfile runs that same command. Point `SQLITE_DIR` at a persistent folder when you are not using `DATABASE_URL`.

### Render

Use one web service in Ohio, next to the Neon database. Pick Docker, leave the start command empty, and choose Starter or larger so a disk is allowed. Mount a 1 GB disk at `/app/media`. Keep the instance count at 1.

Set `DJANGO_DEBUG=0`, a new `DJANGO_SECRET_KEY`, `DJANGO_SECURE_SSL=1`, `WEB_CONCURRENCY=1`, and the pooled `DATABASE_URL`. Render fills in its own hostname. Add a custom domain to `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` only after you attach one. Health check path: `/accounts/login/`.

The container runs migrations on boot. Do not run `seed_demo`. Open the Shell and run `python manage.py createsuperuser`, then set that user's role to Admin. If migrate cannot take a lock, redeploy once with Neon's direct URL, then switch `DATABASE_URL` back to the pooled URL.
