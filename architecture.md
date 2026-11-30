# Sitewatch architecture

Sitewatch is a phone-first Django app for facility rounds. An inspector submits a checklist and a photo. A supervisor watches machine status and alerts. The dashboard polls `/api/live-status/` every 5 seconds.

This document is the contract for the next slices of work. It joins three things: behavior that is wrong today, features that are not built yet, and the engineering gaps that block a real deploy. Neon Postgres is wired and waiting for a connection string. The string itself does not belong in this file.

## How we will work

Broken behavior is fixed one slice at a time.

1. Change the code and add a test that fails on the old behavior.
2. Run the test suite.
3. Commit that slice before starting the next one.

Do not batch unrelated fixes into one commit. Product features in the later sections start only after the broken-behavior slices below are committed.

`seed_demo` stays a local-only command. Never run it against Neon.

## Current shape

One app, `monitoring`, on Django 5. SQLite is the default database. Gunicorn and WhiteNoise are in the Procfile, and `docker compose up --build` is the one-command deploy. Media uploads live on local disk under `media/`, and the app serves `/media/` to signed-in users on that site.

Roles live on `Profile`: inspector, supervisor, admin. A missing profile is created as inspector.

| Model | Role in the product |
| --- | --- |
| `Site` | A plant or depot. Name and address only. |
| `Equipment` | A machine. Status is operational, warning, critical, or offline. |
| `ChecklistTemplate` / `ChecklistItem` | The questions on a round. Critical items fail the machine harder. |
| `Inspection` / `InspectionResult` / `InspectionPhoto` | One submitted round, its line results, and photos. |
| `Alert` | Created when a round fails. Open means `acknowledged_at` is empty. |

`record_inspection` in `monitoring/services.py` is the only writer of status and alerts. Critical fail sets Critical and opens a critical alert. Any other fail sets Warning and opens a warning alert. A clean round sets Operational and opens nothing.

The UI is server-rendered and mobile. Tabs are Dashboard, Inspect, Alerts, and Sites. Admin has a Manage page that can create a site, a machine, or a checklist line. Django admin can edit everything else.

## Broken behavior, in commit order

Each slice gets its own commit after the tests pass.

### 1. Status and alerts tell the same story

Today a later passing round sets the machine back to Operational and leaves the old alert open. Acknowledging an alert does not change the machine status. `offline` is only a stored flag. The next round overwrites it, and the phone UI cannot set it.

Target rules:

- A failing round still opens one alert and sets warning or critical, as it does now.
- A passing round sets Operational and resolves every still-open alert on that machine. Resolution is its own timestamp, tied to the inspection. It must not pretend a supervisor acknowledged the alert.
- Acknowledge means a supervisor or admin has seen the alert. It does not change machine status and does not count as resolved.
- The dashboard "open alerts" count is unresolved alerts, including ones already acknowledged.
- `offline` is a manual hold. Rounds do not clear it and do not downgrade it. Manage and the machine page grow an explicit action to set and clear offline. While offline, the machine stays out of the inspection-driven status.

### 2. A machine uses its own checklist

`default_template()` always loads the oldest `ChecklistTemplate`. Extra templates created in Django admin are ignored, so a boiler and a forklift share one list.

Target: `Equipment` points at a `ChecklistTemplate`. Inspect loads that template. Manage can choose the template when adding a machine. Existing rows attach to the current default template in a migration.

### 3. Manage can change what it creates

The Manage page only inserts. It also queries sites and machines and never renders them. There is no edit, reorder, or archive.

Target: from Manage, an admin can rename a site, edit a machine, mark a machine offline, reorder checklist lines, and archive a site, machine, or line. Archive hides it from new rounds and keeps old inspections intact. Hard delete stays in Django admin.

### 4. A critical fail needs evidence

The photo field is optional, and the form accepts only one file, even though `InspectionPhoto` is a one-to-many.

Target: a round that fails a critical line is rejected without at least one image. The form accepts more than one image. A non-critical fail can still be submitted without a photo.

### 5. History is not silently cut off

The dashboard keeps 5 inspections, the machine page keeps 8, and the alerts page keeps 40. Older rows disappear from the product UI.

Target: dashboard widgets stay short. Machine history, the alerts page, and a new inspections list paginate. Filters are site, machine, result, and whether the alert is unresolved.

### 6. Alerts refresh the same way the dashboard does

Only the dashboard polls. The alerts page stays stale until a full reload.

Target: the alerts page polls `/api/live-status/` and redraws the unresolved list. Acknowledge still posts and reloads.

## Features to add after the slices above

Build these only once the six slices are committed. Order is the order to build them.

1. **Corrective action.** An unresolved alert can be assigned to a person with a due date, a fix note, and a close-out photo. The passing round from slice 1 is the quick close. This is the close with a named owner.
2. **Schedule and overdue.** Each machine has a frequency. The dashboard shows due today and overdue. A machine with no round inside its window is overdue even when its last status was operational.
3. **Site assignment.** An inspector or supervisor is linked to one or more sites. Lists, inspect, and `/api/live-status/` only return those sites. Admin sees everything.
4. **QR code on a machine.** The machine page shows a code that opens `inspect/new/?equipment=<id>` on the phone camera.
5. **Offline queue.** A small service worker stores a finished round on the phone when the network drops, and submits it when the network returns. Plant floors are the reason.
6. **Push when a critical alert opens.** Email first, web push second. Polling only helps a supervisor who already has the dashboard open.
7. **Trends.** Inspections per day, fail rate by machine, and time from alert open to acknowledge. The four status counts on the dashboard link to the filtered list.

In-app user invite, password reset, and role change belong with site assignment. Until that ships, users are created in Django admin and their `Profile.role` is set there.

## Engineering gaps

| Gap | What we will do |
| --- | --- |
| SQLite only | Done as preparation. `DATABASE_URL` selects Postgres. Unset keeps SQLite. See Neon below. |
| Production media | Done. Signed-in users who can see the site get `/media/` from the app when debug is off. Docker keeps the files in the `sitewatch-media` volume. Object storage can replace that later. Do not commit uploaded photos. |
| No one-command user admin | Covered by the invite feature. Do not invent a second user system before site assignment. |
| Plain-text 403 | `require_roles` returns a bare `HttpResponseForbidden`. Render it inside the app shell so a rejected inspector still sees the tabs. |
| Thin tests | Each broken-behavior slice adds the test that locks the new rule. The existing two tests in `monitoring/tests.py` stay. |
| No CI | A workflow that runs `python manage.py test` on push. Add it when the first logic slice lands, so CI watches the new tests. |
| No container | Done. `docker compose up --build` migrates and starts Gunicorn. The Procfile remains for a host that builds from `requirements.txt`. |
| No error reporting | Add structured logging first. A hosted error tracker waits until the app has a public URL. |
| Secrets in the environment | `.env` is gitignored. `load_env_file` fills only keys that are not already set, so a host's real environment wins over a leftover file. |

Login rate limiting and two-factor auth are out of scope until the app is on the public internet.

## Neon Postgres

The app is ready for a Neon URL and does not have one yet.

- Put the URL in `.env` as `DATABASE_URL`. That file is gitignored. Do not paste it into this document, into settings, or into a commit.
- `.env.example` has an empty `DATABASE_URL` so the variable name is visible.
- With the variable unset, Django keeps using `db.sqlite3`.
- `config/database.py` parses `postgres://` and `postgresql://`. `sslmode=require` is added when the URL omits it, because Neon rejects non-SSL connections.
- A host containing `-pooler` sets `CONN_MAX_AGE` to 0 and disables server-side cursors. That matches Neon's PgBouncer transaction pool.
- A direct host sets `CONN_MAX_AGE` to 60 and turns on connection health checks, so a suspended Neon compute does not leave a dead connection in the worker.
- The driver is `psycopg` 3, listed in `requirements.txt`. Django's backend is `django.db.backends.postgresql`.
- Run the web process on the pooled URL. If `migrate` fails on the pooler lock, run that one command with the direct URL from the Neon dashboard, then switch `DATABASE_URL` back to the pooled URL.
- After the URL is in `.env`: install requirements, run `migrate`, then `createsuperuser`. Do not run `seed_demo`.

When the Neon link is available, the only change is writing it into `.env` and applying migrations. No further settings work is required unless the URL form is different from a standard libpq URL.

## Request flow

```mermaid
flowchart LR
  inspector[Inspector phone] --> inspect[Inspect form]
  inspect --> record[record_inspection]
  record --> inspection[(Inspection)]
  record --> status[Equipment status]
  record --> alert[(Alert)]
  alert --> dashboard[Dashboard poll]
  supervisor[Supervisor] --> ack[Acknowledge]
  ack --> alert
```

After slice 1, the passing path writes a resolution onto the open alert. Acknowledge still only records who saw it.

## What is deliberately unchanged

- Server-rendered templates, not a separate frontend.
- Five-second polling, not WebSockets, until push notifications exist.
- Three roles on `Profile`, not Django groups.
- WhiteNoise for static files and Gunicorn for the process.
