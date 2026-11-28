# Omni Fantasy: merging dev into prod

Goal: put the draft page, multi-season support, history, and the API lockdown onto the live site
**without losing or changing any current data**, with a tested way back.

Everything below was rehearsed against a Postgres 16 database built with the pre-draft production
schema: row counts, per-drafter points and the schema all came out as expected, a second run of the
migration is a no-op, and restoring the backup returned the database exactly to its old state.

Commands assume you're in the project folder (dev: `~/omni-fantasy-dev`, prod: your prod folder) and
that the `db` service uses `POSTGRES_USER` / `POSTGRES_DB` from `.env`.

**Where each part runs (this is what keeps dev safe):**

| Section | Runs in | Touches |
|---|---|---|
| 0. Before you start | dev folder (git only) + a read-only query on prod | adds a git commit and tag to dev; nothing else |
| 1. Rehearsal | dev folder | a **separate scratch database** (`omni_rehearsal`) and a temporary container; dev's own database and running app are untouched |
| 2-4. Deploy / verify / rollback | **prod folder only** | prod |

Sections 2-4 include commands that drop and recreate `$POSTGRES_DB`. Run `pwd` first and confirm you are
in the **prod** folder. In the dev folder that same command would wipe dev's database.

---

## 0. Before you touch anything

**Check prod for the one thing that can block the migration.** The new rules say one drafter per team
per league. The old admin page allowed the same team to be picked twice. Run this against prod; it
should print nothing:

```bash
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
SELECT p.league_id, t.name, count(*) FROM picks p JOIN teams t ON t.id = p.team_id
GROUP BY p.league_id, t.name, p.team_id HAVING count(*) > 1;"'
```

If rows come back, fix those picks in prod's admin page (Manage Picks) first. (The migration also
checks this itself and refuses to change anything if it finds one.)

**Commit and tag the dev code you're about to ship:**

```bash
git add -A && git commit -m "Multi-season, draft page, API lockdown"
git tag merge-candidate
```

**Make sure the merge only carries code, not environment settings.** Dev and prod have different
`.env` files (and probably different compose settings). If those are tracked in git, a `git pull` on
prod would overwrite prod's with dev's. Check from the dev folder:

```bash
git ls-files | grep -E '(^|/)\.env$|\.sql$'           # should print nothing (no secrets or dumps tracked)
git check-ignore -v .env                               # should print a .gitignore rule for .env
git diff --stat origin/main HEAD -- . ':!api'          # everything listed here ALSO changes prod
```

The last command should list nothing outside `api/` (or only files you meant to change). If it lists
`docker-compose.yaml` or the Dockerfile because dev's differs from prod's, keep dev-only settings (the
`./api` bind mount, dev ports, `ENABLE_SCHEDULER=false`) in a `docker-compose.override.yml` that is
git-ignored and exists only in the dev folder, so the shared compose file is identical in both.

**Prod `.env`:** add the new settings (copy the values from dev, but see the security note). Leave
texting off until draft day.

```
SITE_URL=https://your-site-address        # used in draft text links
NOTIFY_ENABLED=false                       # flip to true only when the draft starts
SMS_GATE_URL=http://100.x.x.x:8080/message # can also be set later in Admin > Draft Setup
SMS_GATE_USER=...
SMS_GATE_PASS=...
TELEGRAM_BOT_TOKEN=...                     # only needed for commissioner alerts
TELEGRAM_CHAT_ID=...
COMMISSIONER_PHONE=...
```

**Security:** the dev `.env` you pasted earlier in our chat contained the admin password and
`SECRET_KEY`. Use **new** long random values for both on prod (`openssl rand -hex 32` makes a good
`SECRET_KEY`). Changing them only logs you out of admin.

---

## 1. Rehearsal (non-destructive, do this first, ideally a few days before)

This runs the real migration on a copy of prod's data inside the dev stack. Prod isn't touched.

```bash
# 1a. Backup prod (also your rollback file). Run in the PROD folder.
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' \
  > ~/prod_backup_$(date +%F).sql
ls -lh ~/prod_backup_*.sql          # should be well over 0 bytes

# 1b. In the DEV folder: load it into a scratch database
cd ~/omni-fantasy-dev
set -a; . ./.env; set +a
docker compose exec -T db psql -U "$POSTGRES_USER" -d postgres -c "CREATE DATABASE omni_rehearsal OWNER $POSTGRES_USER"
docker compose exec -T db psql -U "$POSTGRES_USER" -d omni_rehearsal < ~/prod_backup_YYYY-MM-DD.sql

# 1c. Run the migration against the scratch copy (add --league-id N if prod has several leagues)
docker compose run --rm \
  -e DATABASE_URL="postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@db:5432/omni_rehearsal" \
  api python migrate_prod.py

# 1d. Boot the new code on the copy at http://<host>:4547 (scheduler and texting off)
docker compose run --rm -p 4547:8000 \
  -e DATABASE_URL="postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@db:5432/omni_rehearsal" \
  -e ENABLE_SCHEDULER=false -e NOTIFY_ENABLED=false \
  api
```

Click through the copy: standings totals and every drafter's total match the live site, each sport's
page, schedule, history, admin login, and every admin page. Try **Start New Season** on the copy
and then throw it away; it can't affect prod. Stop the app with Ctrl-C, then clean up:

```bash
docker compose exec -T db psql -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE omni_rehearsal WITH (FORCE)"
```

If anything in the rehearsal looks wrong, **stop here and tell me**. Nothing real has changed.

---

## 2. The real deploy (about 10 minutes, pick a quiet time)

The migration only adds columns/constraints and gives each drafter a personal link token. It never
deletes or rewrites results, picks, drafters or teams. The site is down only while the API is stopped.

```bash
cd ~/omni-fantasy                      # PROD folder
set -a; . ./.env; set +a

# 2a. Record "before" numbers
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -F ' ' -c "
SELECT 'sports',count(*) FROM sports UNION ALL SELECT 'teams',count(*) FROM teams
UNION ALL SELECT 'leagues',count(*) FROM leagues UNION ALL SELECT 'drafters',count(*) FROM drafters
UNION ALL SELECT 'picks',count(*) FROM picks UNION ALL SELECT 'results',count(*) FROM results;" > ~/before.txt
cat ~/before.txt
# also note each drafter's total on the live /standings page (screenshot is fine)

# 2b. Stop the app (leave the database running) and take the FINAL backup
docker compose stop api
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' \
  > ~/prod_backup_final_$(date +%F_%H%M).sql
git tag pre-merge                      # marks the OLD prod code, for rollback

# 2c. Bring in the new code (merge dev into main, push, then:)
git pull                               # or copy the files over, if prod isn't a git checkout

# 2d. Build, migrate (with the API still stopped), start
docker compose build api
docker compose run --rm api python migrate_prod.py      # add --league-id N if prod has several leagues
docker compose up -d api
docker compose logs --tail=30 api      # look for "Application startup complete"
```

If the file permission crash-loop from before appears (`Permission denied: '/app/main.py'`):
`chown -R 1000:1000 api && docker compose restart api` (use your `PUID:PGID`).

---

## 3. Verify (5 minutes)

```bash
# row counts must be identical to before (new tables like drafts are extra and expected)
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -F ' ' -c "
SELECT 'sports',count(*) FROM sports UNION ALL SELECT 'teams',count(*) FROM teams
UNION ALL SELECT 'leagues',count(*) FROM leagues UNION ALL SELECT 'drafters',count(*) FROM drafters
UNION ALL SELECT 'picks',count(*) FROM picks UNION ALL SELECT 'results',count(*) FROM results;" | diff - ~/before.txt && echo SAME
```

- [ ] `/standings`: every drafter's total matches what you noted before.
- [ ] Sports, Schedule, Drafters, a drafter's page, History all load.
- [ ] Admin login works with the **new** password; the Admin page shows your one league as the default.
- [ ] No Draft tab on the public site (expected until you make a draft visible).
- [ ] Lockdown: `curl -s https://your-site/leagues/1/drafters` shows only `id`, `name`, `league_id`
      (no `access_token`/`phone`), and `curl -s -X DELETE https://your-site/results` returns 401.
- [ ] Admin > Draft Setup shows each drafter's personal link (they were generated by the migration).
- [ ] Optional: compare schemas. Run `docker compose exec -T api python schema_sig.py > x.txt` in
      dev and in prod and `diff` the two files.

---

## 4. Rollback (if anything is off)

Restores prod to exactly how it was before step 2. Anything entered after the final backup is lost,
which is why you do this in a quiet window. (Scheduled ingests refill results on their own.)

```bash
docker compose stop api
docker compose exec -T db psql -U "$POSTGRES_USER" -d postgres \
  -c "DROP DATABASE \"$POSTGRES_DB\" WITH (FORCE)" -c "CREATE DATABASE \"$POSTGRES_DB\" OWNER $POSTGRES_USER"
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < ~/prod_backup_final_YYYY-MM-DD_HHMM.sql
git checkout pre-merge                 # the old code
docker compose up -d --build api
```

---

## 5. After the merge

- **Dev stays separate.** The merge moves code only. Dev's database (including your test leagues and
  drafts) never goes to prod, and prod's data never lands in dev unless you restore a dump on purpose.
- **Future changes:** build and test in dev as you have been. If a change alters tables, put it in a small
  re-runnable migration script (like `migrate_multi_season.py`), because the app only auto-creates *new*
  tables, not new columns. Then repeat sections 0-3 for it: rehearse on a copy of prod, then deploy.
- **Refreshing dev with current prod data** (overwrites dev's data, including test leagues): restore a
  fresh prod dump into dev's database the same way section 1b loads it into the scratch one.

- Keep `NOTIFY_ENABLED=false` until you're ready to start a real draft.
- Next season (before the Super Bowl): Admin > Leagues > **Start New Season**, fix drafters/teams,
  Admin > Draft Setup for the new league, then make it visible.
- Add next season's golf/tennis event IDs and schedule dates once ESPN publishes them.
- Leave the old league as the default until its last sport finishes, then **Archive + retire** it.