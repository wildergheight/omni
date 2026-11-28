# api/migrate_multi_season.py
"""
One-time migration: each league owns its own sports (and so its own teams/results).

  sports.league_id        NEW, NOT NULL, FK -> leagues.id   (existing sports go to ONE league)
  sports.slug             no longer unique on its own; unique per league instead
  leagues.is_default      NEW boolean
  leagues.is_archived     NEW boolean

Safe to re-run (it skips anything already done) and runs in a single transaction,
so a failure leaves the database untouched.

Usage (inside the api container):
    python migrate_multi_season.py                 # assigns existing sports to the lowest-id league
    python migrate_multi_season.py --league-id 1   # ...or to a league you name (required if >1 league)

Take a pg_dump first.
"""
import argparse
import sys

from sqlalchemy import inspect, text

from database import engine


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--league-id", type=int, default=None,
                    help="league that owns the existing sports (default: the only/lowest-id league)")
    args = ap.parse_args()

    with engine.begin() as conn:
        insp = inspect(conn)

        leagues = [r[0] for r in conn.execute(text("SELECT id FROM leagues ORDER BY id"))]
        if not leagues:
            sys.exit("No leagues exist, so there is nothing to assign the existing sports to. "
                     "Create a league first.")

        owner = args.league_id
        if owner is None:
            if len(leagues) > 1:
                sys.exit(f"Found {len(leagues)} leagues {leagues}. Re-run with --league-id N to say "
                         "which one owns the existing sports.")
            owner = leagues[0]
        elif owner not in leagues:
            sys.exit(f"League {owner} doesn't exist (found {leagues}).")
        print(f"Existing sports will belong to league {owner}.")

        # ── sports.league_id ──
        sport_cols = {c["name"] for c in insp.get_columns("sports")}
        if "league_id" not in sport_cols:
            conn.execute(text("ALTER TABLE sports ADD COLUMN league_id INTEGER"))
            print("  + sports.league_id")
        n = conn.execute(text("UPDATE sports SET league_id = :lid WHERE league_id IS NULL"),
                         {"lid": owner}).rowcount
        if n:
            print(f"  ~ assigned {n} existing sport(s) to league {owner}")
        conn.execute(text("ALTER TABLE sports ALTER COLUMN league_id SET NOT NULL"))

        fks = insp.get_foreign_keys("sports")
        if not any(fk["constrained_columns"] == ["league_id"] for fk in fks):
            conn.execute(text("ALTER TABLE sports ADD CONSTRAINT fk_sports_league "
                              "FOREIGN KEY (league_id) REFERENCES leagues(id)"))
            print("  + foreign key sports.league_id -> leagues.id")

        # ── slug: unique per league instead of globally ──
        for uc in insp.get_unique_constraints("sports"):
            if uc["column_names"] == ["slug"]:
                conn.execute(text(f'ALTER TABLE sports DROP CONSTRAINT "{uc["name"]}"'))
                print(f"  - dropped global unique constraint {uc['name']}")
        for ix in insp.get_indexes("sports"):
            if ix.get("unique") and ix["column_names"] == ["slug"]:
                conn.execute(text(f'DROP INDEX "{ix["name"]}"'))
                print(f"  - dropped global unique index {ix['name']}")
        names = {uc["name"] for uc in insp.get_unique_constraints("sports")}
        if "uq_sports_league_slug" not in names:
            conn.execute(text("ALTER TABLE sports ADD CONSTRAINT uq_sports_league_slug "
                              "UNIQUE (league_id, slug)"))
            print("  + unique (league_id, slug)")

        # ── leagues flags ──
        league_cols = {c["name"] for c in insp.get_columns("leagues")}
        for col in ("is_default", "is_archived"):
            if col not in league_cols:
                conn.execute(text(f"ALTER TABLE leagues ADD COLUMN {col} BOOLEAN NOT NULL DEFAULT FALSE"))
                print(f"  + leagues.{col}")
        has_default = conn.execute(text("SELECT 1 FROM leagues WHERE is_default LIMIT 1")).first()
        if not has_default:
            conn.execute(text("UPDATE leagues SET is_default = TRUE WHERE id = :lid"), {"lid": owner})
            print(f"  ~ league {owner} marked as the default league")

    print("Migration complete.")


if __name__ == "__main__":
    main()
