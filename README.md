# Valorant Stats Aggregator

[![CI](https://github.com/ixng/valorant-stats-aggregator/actions/workflows/ci.yml/badge.svg)](https://github.com/ixng/valorant-stats-aggregator/actions/workflows/ci.yml)

One combined stat table across several Valorant accounts, plus per-account breakdowns.

I made this because Tracker.gg shows each account separately, so there is inconvenience in having multiple tabs open when I am trying to check multiple accounts all at once (definitely NOT because I have multiple smurf accounts).

## What it does now

It pulls the match data for every account I own into a PostgreSQL database and aggregates across any combination of them. A match two of my accounts played together counts once.

- **A private dashboard**, built with Django and htmx. Pick the accounts, the act and the dates, and see win rate, K/D, ACS, ADR, headshot %, KAST and rank. It splits them by agent, role, map, weapon, side, month and act, and lists every competitive match.
- **A public JSON API** on Cloudflare Workers, serving totals only: **https://valstats-api.ixng.workers.dev**
- **A terminal report** with the same figures.

Every raw API response is stored, so a new stat can be worked out for old matches without fetching them again. The figures were [checked against Tracker.gg](DESIGN.md#verification) for one account over one act, and all seven figures matched.

It runs on my own machine for now, with one user.

## What I am aiming for

A small web app other people can use:

- sign in with Riot and link the accounts you own
- see your stats combined across all of them
- make a group with friends and compare stats on a leaderboard, showing only people who agreed to join
- have new matches fetched in the background, with the API limit shared fairly between users

| Stage | State |
|---|---|
| Pipeline, stats and public API | done |
| Django dashboard and PostgreSQL | in progress |
| User accounts and friend groups | not started |
| Running on a server, on a schedule | not started |

## Set it up

These steps are for a Mac with [Homebrew](https://brew.sh). You need Python 3.12 or later and an API key from the [HenrikDev unofficial VALORANT API](https://docs.henrikdev.xyz/valorant/general). Accounts have to be on the EU region, on PC.

**1. Get the code**

```bash
git clone https://github.com/ixng/valorant-stats-aggregator.git
cd valorant-stats-aggregator
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**2. Install PostgreSQL 18**

```bash
brew install postgresql@18
brew services start postgresql@18
echo 'export PATH="/opt/homebrew/opt/postgresql@18/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
```

**3. Create the database**

```bash
createdb --locale=C --template=template0 valstats
```

**4. Add your settings**

```bash
cp .env.example .env
```

Open `.env` and put your API key after `HENRIK_KEY=`. The other settings already suit a local setup. `.env` is gitignored, so the key stays on your machine.

**5. Choose the accounts**

Replace mine in `accounts.toml` with yours, one block per account:

```toml
[[accounts]]
name = "donner kebab"
tag = "bossm"
```

**6. Create the tables and your login**

```bash
python manage.py migrate
python manage.py createsuperuser
```

**7. Fetch your matches**

```bash
python manage.py ingest
```

The first run fetches everything the API still holds, so it takes several minutes. Later runs only fetch what is new.

**8. Open the dashboard**

```bash
python manage.py runserver
```

Sign in at http://127.0.0.1:8000/.

**To run the tests**, with PostgreSQL running:

```bash
pip install -r requirements-dev.txt
pytest
```

## More

- [REFERENCE.md](REFERENCE.md): every command and option, the public API, the tests and the project layout
- [DESIGN.md](DESIGN.md): why it is built this way, how the figures were checked, and the limits of the data
