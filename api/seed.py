# api/seed.py
"""
Seeds a league's sports and teams from seeds/*.csv. Additive: it only adds what's
missing and never removes or duplicates anything.

    python seed.py            # the default league
    python seed.py 2          # a specific league id

If no league exists yet, one is created so a fresh database can be seeded.
Note: re-seeding re-adds any CSV team that's missing from the league, so if you
drop a team/player for a new season, drop it from the CSV too.
"""
import csv
import glob
import sys

from database import SessionLocal
from leagues import default_league
from models import League, Sport, Team


def seed_league(db, league):
    sports_added = teams_added = 0

    # 1. sports (only slugs this league doesn't have yet)
    with open("seeds/sports.csv") as f:
        for row in csv.DictReader(f):
            exists = db.query(Sport).filter_by(slug=row["slug"], league_id=league.id).first()
            if not exists:
                db.add(Sport(
                    league_id=league.id,
                    name=row["name"],
                    slug=row["slug"],
                    scoring_type=row["scoring_type"],
                    season_year=int(row["season_year"]),
                ))
                sports_added += 1
    db.commit()

    # 2. teams from each CSV, into this league's sports
    sport_by_slug = {s.slug: s for s in db.query(Sport).filter_by(league_id=league.id)}
    for filepath in sorted(glob.glob("seeds/teams_*.csv")):
        with open(filepath) as f:
            for row in csv.DictReader(f):
                sport = sport_by_slug.get(row["sport_slug"])
                if not sport:
                    print(f"  skipped {row['name']!r}: league has no sport '{row['sport_slug']}'")
                    continue
                exists = db.query(Team).filter_by(name=row["name"], sport_id=sport.id).first()
                if not exists:
                    db.add(Team(name=row["name"], sport_id=sport.id))
                    teams_added += 1
    db.commit()
    return sports_added, teams_added


def main():
    db = SessionLocal()
    try:
        if len(sys.argv) > 1:
            league = db.get(League, int(sys.argv[1]))
            if not league:
                sys.exit(f"League {sys.argv[1]} not found")
        else:
            league = default_league(db)
            if not league:
                with open("seeds/sports.csv") as f:
                    year = min(int(r["season_year"]) for r in csv.DictReader(f))
                league = League(name=f"Omni Fantasy {year}", season_year=year, is_default=True)
                db.add(league)
                db.commit()
                print(f"No league existed, created '{league.name}'.")
        sports_added, teams_added = seed_league(db, league)
        print(f"Seeded league {league.id} ({league.name}): +{sports_added} sports, +{teams_added} teams.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
