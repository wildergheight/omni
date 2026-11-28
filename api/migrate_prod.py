# api/migrate_prod.py
"""
Brings a PRODUCTION-era database up to the current code, in one command.

  1. Draft-era schema     drafters.phone, drafters.access_token (every existing drafter gets a
                          fresh random personal link token), and the "one drafter per team per
                          league" rule on picks.
  2. Multi-season schema  everything in migrate_multi_season.py (sports.league_id, per-league slug
                          uniqueness, leagues.is_default / is_archived).

New tables (drafts, draft_slots, notifications, season_archives, app_settings) are created by the
app itself on startup, so they are not handled here.

Safe to re-run: every step checks whether it is already done. Each part runs in its own
transaction, so a failure leaves that part untouched. It never deletes or rewrites existing
results, picks, drafters or teams.

Usage (with the API stopped, from the api/ folder or inside the container):
    python migrate_prod.py                  # existing sports go to the only league
    python migrate_prod.py --league-id 1    # ...or name the league (required if there are several)

Take a pg_dump first.
"""
import secrets
import sys

from sqlalchemy import inspect, text

from database import engine

EXPECTED = {   # what a production database must already have before we touch it
    "leagues":  {"id", "name", "season_year"},
    "sports":   {"id", "name", "slug", "scoring_type", "season_year", "is_complete"},
    "teams":    {"id", "name", "sport_id"},
    "drafters": {"id", "name", "league_id"},
    "picks":    {"id", "drafter_id", "team_id", "league_id", "pick_number", "is_flex"},
    "results":  {"id", "sport_id", "team_id", "placement", "points", "is_finalized"},
}


def preflight(insp):
    problems = []
    tables = set(insp.get_table_names())
    for table, cols in EXPECTED.items():
        if table not in tables:
            problems.append(f"table '{table}' is missing")
            continue
        have = {c["name"] for c in insp.get_columns(table)}
        for c in sorted(cols - have):
            problems.append(f"column {table}.{c} is missing")
    if problems:
        sys.exit("This doesn't look like the expected production database:\n  - "
                 + "\n  - ".join(problems)
                 + "\nNothing was changed. Check you are pointing at the right database.")


def check_pick_duplicates(conn, insp):
    """Refuse (before changing anything) if a team is picked more than once in a league."""
    names = {uc["name"] for uc in insp.get_unique_constraints("picks")}
    already = "uq_picks_league_team" in names or any(
        sorted(uc["column_names"]) == ["league_id", "team_id"] for uc in insp.get_unique_constraints("picks"))
    if already:
        return
    dupes = conn.execute(text(
        "SELECT p.league_id, t.name, count(*) FROM picks p JOIN teams t ON t.id = p.team_id "
        "GROUP BY p.league_id, t.name, p.team_id HAVING count(*) > 1 ORDER BY 1, 2")).all()
    if dupes:
        lines = "\n  - ".join(f"league {l}: {n} picked {c} times" for l, n, c in dupes)
        sys.exit("Can't add the 'one drafter per team' rule: some teams are picked more than once:\n  - "
                 + lines + "\nFix those picks in the admin page (Manage Picks), then re-run. Nothing was changed.")


def draft_era_schema():
    with engine.begin() as conn:
        insp = inspect(conn)
        preflight(insp)
        check_pick_duplicates(conn, insp)      # refuse up front, before any change is made or printed

        # ── drafters.phone / drafters.access_token ──
        cols = {c["name"] for c in insp.get_columns("drafters")}
        if "phone" not in cols:
            conn.execute(text("ALTER TABLE drafters ADD COLUMN phone VARCHAR"))
            print("  + drafters.phone")
        if "access_token" not in cols:
            conn.execute(text("ALTER TABLE drafters ADD COLUMN access_token VARCHAR"))
            print("  + drafters.access_token")

        # a random personal link token for every drafter that doesn't have one (cryptographically random)
        existing = {r[0] for r in conn.execute(text("SELECT access_token FROM drafters WHERE access_token IS NOT NULL"))}
        missing = [r[0] for r in conn.execute(text("SELECT id FROM drafters WHERE access_token IS NULL ORDER BY id"))]
        for drafter_id in missing:
            token = secrets.token_hex(6)
            while token in existing:
                token = secrets.token_hex(6)
            existing.add(token)
            conn.execute(text("UPDATE drafters SET access_token = :t WHERE id = :i"), {"t": token, "i": drafter_id})
        if missing:
            print(f"  ~ gave {len(missing)} existing drafter(s) a personal draft link token")

        has_unique = any(uc["column_names"] == ["access_token"] for uc in insp.get_unique_constraints("drafters")) \
            or any(ix.get("unique") and ix["column_names"] == ["access_token"] for ix in insp.get_indexes("drafters"))
        if not has_unique:
            conn.execute(text("ALTER TABLE drafters ADD CONSTRAINT drafters_access_token_key UNIQUE (access_token)"))
            print("  + unique(drafters.access_token)")

        # ── picks: one drafter per team per league ──
        names = {uc["name"] for uc in insp.get_unique_constraints("picks")}
        has_pick_rule = "uq_picks_league_team" in names or any(
            sorted(uc["column_names"]) == ["league_id", "team_id"] for uc in insp.get_unique_constraints("picks"))
        if not has_pick_rule:
            conn.execute(text("ALTER TABLE picks ADD CONSTRAINT uq_picks_league_team UNIQUE (league_id, team_id)"))
            print("  + unique(picks.league_id, picks.team_id)")


def check_league_owner(conn, league_id_arg):
    """The multi-season step needs to know which league owns the existing sports; refuse early if unclear."""
    leagues = [r[0] for r in conn.execute(text("SELECT id FROM leagues ORDER BY id"))]
    if not leagues:
        sys.exit("No leagues exist, so there is nothing to assign the existing sports to. Nothing was changed.")
    if league_id_arg is None and len(leagues) > 1:
        sys.exit(f"Found {len(leagues)} leagues {leagues}. Re-run with --league-id N to say which one owns "
                 "the existing sports. Nothing was changed.")
    if league_id_arg is not None and league_id_arg not in leagues:
        sys.exit(f"League {league_id_arg} doesn't exist (found {leagues}). Nothing was changed.")


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--league-id", type=int, default=None)
    args, _ = ap.parse_known_args()

    # every refusal happens here, before anything is changed
    with engine.connect() as conn:
        insp = inspect(conn)
        preflight(insp)
        check_pick_duplicates(conn, insp)
        check_league_owner(conn, args.league_id)

    print("Step 1/2: draft-era schema")
    draft_era_schema()
    print("Step 2/2: multi-season schema")
    import migrate_multi_season
    migrate_multi_season.main()      # reads --league-id from the command line
    print("\nAll done. Start the app; it creates the new tables (drafts, notifications, ...) on startup.")


if __name__ == "__main__":
    main()
