# Travel Planner

A small self-hosted trip planner and flight tracker. Group flights, stays and
other travel arrangements into trips, while tracked flights continue to show
live departure/arrival times, terminals and gates, with email alerts for changes.

Built around the [FlightAware AeroAPI](https://www.flightaware.com/aeroapi)
personal plan, so refresh is deliberately lazy and adaptive to keep you inside
the free monthly credit.

<img width="1668" height="977" alt="Screenshot 2026-12-09 at 10 41 10 AM" src="https://github.com/user-attachments/assets/eb6b3436-1987-46fa-be01-408a1dd9b54a" />


## Features

- **Trip itineraries** — group tracked flights with hotels, Amtrak, rental cars,
  activities, restaurant reservations and flexible "other" entries.
- **Matching itinerary icons** — each item type has a clear emoji badge, such as
  ✈️ Flight, 🏨 Hotel, 🚆 Amtrak, 🚗 Rental car, 🎟️ Activity, 🍽️ Restaurant,
  and 📌 Other.
- **Type-specific booking details** — dates/times, locations, confirmation
  references, links, and notes for each kind of item.
- **Amtrak live status** — optional API.SH integration checks trains every
  30 minutes on their service/travel dates and emails on meaningful status
  changes.
- **Train station suggestions** — optional Transitland-powered suggestions for
  departure and arrival stations, with manual entry still available. Search
  results prioritize exact station-name matches over broad full-text matches,
  so typing `South Station` surfaces Boston's South Station before unrelated
  stops that mention "south" or "station". The provider returns state/province
  context, not city names.
- **Per-user trips** — trips and itinerary entries are private to the account
  that created them; existing flights remain unassigned until placed in a trip.
- **Track any flight by number and date** — IATA (`EI136`) or ICAO (`EIN136`)
  idents, resolved to the right leg and codeshare automatically.
- **Live details** — scheduled/estimated/actual departure and arrival times,
  terminals and gates, aircraft type and registration, and status
  (scheduled, departed, en route, landed, cancelled, diverted).
- **Email alerts** — sent when a flight's status changes, when its
  gate/terminal changes, and a "leaving soon" reminder before departure.
  Each flight's alerts go to the person who added it.
- **Check-in reminders** — an email when a supported airline's standard online
  check-in window opens, with a direct check-in link. No additional API is used.
- **CC emails** — optional comma-separated addresses to CC on every alert for a flight.
- **Multi-user** — a simple file-based login; every tracked flight records its
  owner.
- **Per-user visibility** — each user sees only the flights they added; delete
  and refresh are owner-only.
- **Auto-cleanup** — completed flights (arrived, cancelled or overdue) are
  pruned at the next day's rollover, not before.
- **Budget guardrails** — an adaptive refresh schedule plus a hard daily call
  cap, and an email when the cap is reached.
- **Graceful fallback** — falls back to [airframes.io](https://airframes.io)
  when AeroAPI has no data.
- **Tiny footprint** — one Flask container, no database; state is a single JSON
  file.

## How it works

A background worker inside the web process re-queries flights on an adaptive
schedule: infrequently when a flight is days away, and every few minutes once it
is close to departure or in the air. A cross-process file lock ensures only one
worker refreshes and sends at a time, even with multiple Gunicorn workers — which
also keeps API usage predictable.

Flight data is fetched from AeroAPI (falling back to airframes.io), normalised to
a common shape, and stored alongside an alert snapshot so changes can be diffed
between refreshes. The same worker prunes completed flights once the UTC day
rolls over, so the dashboard stays clean without ever dropping a flight on the
day it landed.

Dates are interpreted as the **local date at the departure airport** — the way a
passenger thinks about "the flight on the 16th" — even though the upstream APIs
key their windows by UTC.

## Trips and itinerary items

Create a trip with a name, destination and optional dates. Add live-tracked
flights, lodging, Amtrak, rental-car, activity/event, restaurant or other
items to its itinerary. Choosing **Flight** in **Add itinerary item** creates a
tracked flight linked to that trip; its live details show the origin,
destination, local departure and arrival times, and whether each is early, on
time or delayed. Status, gates and alerts work like any other tracked flight.
Removing the Flight item also stops tracking it. The **Amtrak** item has fields
for train number, service date, stations, and departure/arrival times; use
**Other** for non-Amtrak rail services. When `APISH_API_KEY` is configured, the
app requests live stop times every 30 minutes while the itinerary spans the
current US Eastern date. It emails meaningful changes (for example, on-time to
delayed or cancellation); the first result is stored without an alert.

Other types have fields suited to their booking (for example, hotel check-in/out),
plus optional confirmation details, links and notes. Previously saved Train
items continue to display and edit as Amtrak. If `TRANSITLAND_API_KEY` is
configured, Amtrak station fields
offer debounced name suggestions; selecting a match also saves its station ID.
You can always enter a station manually if the service has no match.

Tracked flights remain managed by AeroAPI and keep their existing notifications.
Use the trip selector on a flight to add it to a trip or move it elsewhere.
Flights already in the app are shown as unassigned after the upgrade; they are
not automatically grouped. Trips with an end date before the current UTC date
appear in the Archive section with all itinerary items and tracked flight
history intact. The end date is inclusive, and trips without an end date remain
active. Archived trips remain editable, including their itinerary items and
flight assignments; archival does not stop live tracking or alerts. Deleting a
trip deletes its manual itinerary entries but keeps its
tracked flights, which return to the unassigned list.

There is no email-import or booking-provider sync in this version; itinerary
details are entered manually.

## Quick start

Requires Docker and Docker Compose.

```bash
git clone https://github.com/<you>/FlightStatus.git
cd FlightStatus

cp .env.example .env         # then fill in your keys (see Configuration)
cp .users.example .users     # then set your username/password/email

docker compose up -d --build
```

Then open <http://localhost:40074> and sign in.

## Configuration

All configuration lives in `.env` (copy it from `.env.example`). Only
`AEROAPI_KEY` and `SECRET_KEY` are really required; leave `MAIL_HOST` blank to
disable email alerts entirely.

| Variable | Default | Purpose |
| --- | --- | --- |
| `AEROAPI_KEY` | — | FlightAware AeroAPI key (primary data source). |
| `AIRFRAMES_API_KEY` | — | Optional airframes.io key for the fallback source. |
| `TRANSITLAND_API_KEY` | — | Optional Transitland key for train-station autocomplete. |
| `APISH_API_KEY` | — | Optional API.SH key for live Amtrak train status. One credit per fresh lookup; the account includes 1,000 free credits/month. |
| `SECRET_KEY` | — | Signs the session cookie. Use a long random string. |
| `REFRESH_*_SECONDS` | various | Adaptive refresh intervals by how close the flight is (see `.env.example`; includes separate `REFRESH_CRUISE_SECONDS`, `REFRESH_SCHEDULE_SECONDS` and `REFRESH_NOT_FOUND_SECONDS`). |
| `AEROAPI_MIN_INTERVAL_SECONDS` | `7` | Minimum gap between two AeroAPI calls. |
| `AEROAPI_MAX_DAILY_CALLS` | `30` | Hard daily call cap (UTC day); protects your credit. |
| `MAIL_HOST` | — | SMTP host; blank disables alerts. |
| `MAIL_PORT` | `587` | SMTP port (STARTTLS; `465` uses SSL). |
| `MAIL_USERNAME` / `MAIL_PASSWORD` | — | SMTP credentials (Gmail App Password works). |
| `MAIL_FROM` / `MAIL_FROM_NAME` | — | Visible From address and name. |
| `MAIL_TO` | — | Fallback recipient when a flight's owner has no email. |
| `ALERT_LEAD_MINUTES` | `120` | How long before departure to send the reminder. |
| `ALERT_RETRY_SECONDS` | `300` | Backoff between alert send retries. |

`docker-compose.yml` sets the container timezone (`TZ`), port (`40074:8000`),
and mounts `./data`, `./.users` and `./.env` into the container.

## Users

`.users` holds one account per line:

```
username:password:email
```

The email is optional and used as the alert recipient for flights that user
tracks. The file is bind-mounted read-only into the container and is listed in
`.gitignore` — keep it out of version control.

## Email alerts

When SMTP is configured, alerts are sent for:

- **Status changes** — scheduled → departed → en route → landed, cancellations,
  diversions.
- **Amtrak status changes** — on-time/delayed transitions and cancellations
  when `APISH_API_KEY` is configured.
- **Gate / terminal changes** — at either end of the flight.
- **Leaving soon** — a reminder `ALERT_LEAD_MINUTES` before departure.

Each flight can also list additional CC email addresses (comma-separated) when
added; these are included on all alert emails for that flight.

Duplicate notifications are suppressed by diffing against the previous snapshot.
For Gmail, create an [App Password](https://myaccount.google.com/apppasswords)
(requires 2-Step Verification); the spaces Google shows between the groups are
ignored.

## Flight check-in reminders

When email is configured, the app sends one reminder based on the operating
airline's published online check-in window. It uses the scheduled departure
time and does not make extra provider calls. For codeshares, the operating
carrier is used when the flight provider supplies it.

The built-in table covers major U.S., Canadian, UK and European airlines.
Examples include 24 hours for most U.S./Canadian carriers and British Airways,
30 hours for Lufthansa, 47 hours for Austrian, 24 hours for SWISS, 30 days for
easyJet, 28 days for Jet2, and 72 hours for Ryanair's standard no-reserved-seat
check-in. Some windows depend on route, seat selection or booking details; the
table uses the usual/default case and calls out known exceptions in the email.
Unknown carriers use a 24-hour reminder. The email links to the airline and
cautions that only the airline can confirm a particular booking is eligible to
check in.

The carrier windows and links are maintained in `checkin.py` from official
airline guidance. Airline policies can change; update that table when needed.

## AeroAPI usage

The personal AeroAPI plan includes a $5/month credit and a limit of 10 queries
per minute. This app keeps you inside that:

- Adaptive per-flight refresh intervals (far flights are queried rarely).
- Slower polling during cruise: once airborne, only the ETA moves, so the app
  polls every `REFRESH_CRUISE_SECONDS` until the final hour before arrival, when
  it speeds back up to catch the arrival gate and landing.
- Schedule-only flights (more than ~2 days out) poll less often
  (`REFRESH_SCHEDULE_SECONDS`), because `/schedules` costs roughly four times as
  much per call as `/flights` and schedules rarely change weeks ahead.
- A minimum interval between calls (`AEROAPI_MIN_INTERVAL_SECONDS`).
- A hard daily cap (`AEROAPI_MAX_DAILY_CALLS`); when reached, the app stops
  calling for the rest of the UTC day and emails the admin once.

Live flight data is available roughly −10 days to +2 days from now; beyond that
the app uses the airline schedule endpoint, which provides times but not gates.

## Amtrak status usage

Amtrak status is separate from AeroAPI. The optional API.SH integration makes a
fresh one-credit lookup every 30 minutes only while an itinerary's service and
arrival dates include today in US Eastern time. The API.SH account includes
1,000 free credits per month; calls made with `fresh=1` bypass its 24-hour cache.
Set a spending limit in the API.SH dashboard if you want a hard account-level
ceiling. The app does not query future or past service dates.

## HTTP API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/` | Dashboard (requires login). |
| `GET` | `/login`, `/logout` | Session login/logout. |
| `GET` | `/healthz` | Liveness probe → `{"status":"ok"}`. |
| `GET` | `/api/flights` | List your flights + current data (only flights you added). |
| `POST` | `/api/flights` | Add a flight (`{"ident": "...", "date": "YYYY-MM-DD", "cc": "a@b.com,c@d.com"}`). |
| `PATCH` | `/api/flights/<id>` | Edit a tracked flight's number, departure date, or CC recipients (owner only; changing its identity schedules a fresh lookup). |
| `DELETE` | `/api/flights/<id>` | Stop tracking a flight (owner only; 404 if not yours). |
| `POST` | `/api/flights/<id>/refresh` | Force an immediate refresh (owner only; 403 if not yours). |
| `POST` | `/api/flights/<id>/trip` | Assign a tracked flight to one of your trips (`{"trip_id":"..."}`; empty ID unassigns). |
| `GET`, `POST` | `/api/trips` | List your trips or create a trip. |
| `PATCH`, `DELETE` | `/api/trips/<id>` | Update or delete one of your trips. Deleting unassigns, but does not remove, its tracked flights. |
| `POST` | `/api/trips/<id>/items` | Add a typed itinerary item to a trip. |
| `PUT`, `DELETE` | `/api/trips/<id>/items/<item_id>` | Update or remove one of your trip's itinerary items. |
| `GET` | `/api/stations/search?q=<text>` | Search train stations for the signed-in user (requires `TRANSITLAND_API_KEY`; cache misses are limited to 30 requests per minute per app process). |
| `POST` | `/api/test-email` | Send a test alert email. |

## Project layout

```
app.py             Flask app: auth, storage, refresh worker, API, alerts wiring
providers.py       Data sources (AeroAPI, airframes.io + Transitland) and normalisation
checkin.py         Airline check-in reminder windows and links
alerts.py          Change detection and email rendering
mailer.py          SMTP sending
templates/         index.html, login.html
static/            app.js, style.css, favicon.svg
Dockerfile         python:3.12-slim + gunicorn
docker-compose.yml Port 40074 → 8000, ./data volume
.env.example       Documented configuration template
.users.example     Example accounts file
```

## Security notes

- `.env`, `.users` and `data/` are git-ignored — never commit them; they hold
  API keys, passwords and tracked-flight state.
- The session cookie is signed with `SECRET_KEY`; set it to a long random value.
- Terminate TLS in front of the app (reverse proxy) if exposing it beyond your
  LAN.
