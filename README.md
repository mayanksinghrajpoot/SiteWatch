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

1. Set the variables in `.env.example`. Turn debug off (`DJANGO_DEBUG=0`), set a long `DJANGO_SECRET_KEY`, and list the real host. Set `DJANGO_SECURE_SSL=1` when the site is served over HTTPS. That flag also turns on secure cookies, the SSL redirect, and HSTS.
2. Install dependencies, then apply migrations and collect static files:

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput
```

3. Start the app with the Procfile command:

```bash
gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000}
```

4. Create the first admin with `python manage.py createsuperuser`. In Django admin, set that user's profile role to Admin. After that, invite inspectors and supervisors from Manage. Set `EMAIL_HOST` so those invites and critical-alert emails leave the console.
5. Keep the `media/` folder on persistent disk. Django does not serve uploaded photos when debug is off, so point nginx, or the platform file mount, at `media/` for the `/media/` URL.
