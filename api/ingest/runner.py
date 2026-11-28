# api/ingest/runner.py
from sqlalchemy.orm import Session
from models import Sport, Team, Result, League
from scoring import points_for_placement
# from ingest.bracket import fetch_bracket
from ingest.f1 import fetch_f1_standings
from ingest.golf import fetch_golf_aggregate
from ingest.tennis import fetch_tennis_aggregate
from ingest.nhl import fetch_nhl_bracket
from ingest.nba import fetch_nba_bracket
from ingest.mlb import fetch_mlb_bracket
from ingest.ncaam import fetch_ncaam_bracket
from ingest.cfb import fetch_cfb_bracket


def match_team(name: str, sport_id: int, db: Session) -> Team | None:
    """
    Tries to find a team by exact name first, then partial match.
    Prints a warning if no match found — means your CSV name doesn't
    match what ESPN returned.
    """
    team = db.query(Team).filter_by(name=name, sport_id=sport_id).first()
    if not team:
        # try partial match (e.g. ESPN says "Boston Celtics" but CSV has "Celtics")
        team = db.query(Team).filter(
            Team.sport_id == sport_id,
            Team.name.ilike(f"%{name.split()[-1]}%")
        ).first()
    if not team:
        print(f"  ⚠ No DB match for: '{name}' (sport_id={sport_id})")
    return team


def upsert_result(team: Team, sport: Sport, placement: int, db: Session):
    from scoring import points_for_placement
    points = points_for_placement(placement)
    result = db.query(Result).filter_by(team_id=team.id, sport_id=sport.id).first()
    if result:
        result.placement = placement
        result.points    = points
        result.is_finalized = True
    else:
        result = Result(team_id=team.id, sport_id=sport.id, placement=placement, points=points, is_finalized=True)
        db.add(result)
    print(f"  ✓ {team.name}: {placement} place → {points} pts")


def ingest_sport(sport: Sport, db: Session):
    """Ingest one Sport row (a specific league's copy of a sport)."""
    slug = sport.slug
    print(f"\nIngesting {sport.name} (league {sport.league_id}, season {sport.season_year})...")

    if sport.scoring_type.value == "bracket":
        if slug == "nhl":
            placements = fetch_nhl_bracket(sport.season_year)
        elif slug == "nba":
            placements = fetch_nba_bracket(sport.season_year)
        elif slug == "mlb":
            placements = fetch_mlb_bracket(sport.season_year)
        elif slug == "ncaam":
            placements = fetch_ncaam_bracket(sport.season_year)
        elif slug == "cfb":
            placements = fetch_cfb_bracket(sport.season_year)
        else:
            print(f"  No automatic ingest for '{slug}' yet.")
            return
    elif sport.scoring_type.value == "f1":
        placements = fetch_f1_standings(sport.season_year)
    elif sport.scoring_type.value == "golf":
        placements = fetch_golf_aggregate(sport.season_year)
    elif sport.scoring_type.value == "tennis":
        print("  Tennis: manual entry only — use admin page")
        return
    else:
        print(f"Unknown scoring type: {sport.scoring_type}")
        return

    if not placements:
        print(f"  No results yet — season may be in progress or not started.")
        return

    # Golf (and F1) recompute the full top-8 from scratch every run, so stale
    # rows from earlier in the season (players who've since fallen out of the
    # top 8) need to be cleared before writing the fresh set — otherwise they
    # linger forever since upsert_result only touches players in the new dict.
    if sport.scoring_type.value in ("golf", "f1"):
        db.query(Result).filter_by(sport_id=sport.id).delete()
        db.flush()

    for name, placement in placements.items():
        team = match_team(name, sport.id, db)
        if team:
            upsert_result(team, sport, placement, db)

    db.commit()
    print(f"  Done.")


def ingest_all(db: Session, league_id: int | None = None):
    """
    Ingest every sport of every league that isn't archived (or just one league).
    Each Sport row is ingested with its own season_year, so two seasons can run side by side.
    """
    q = (
        db.query(Sport)
        .join(League, Sport.league_id == League.id)
        .order_by(Sport.league_id, Sport.id)
    )
    if league_id is not None:
        q = q.filter(Sport.league_id == league_id)
    else:
        q = q.filter(League.is_archived.is_(False))

    for sport in q.all():
        try:
            ingest_sport(sport, db)
        except Exception as e:
            db.rollback()
            print(f"  ✗ {sport.slug} (league {sport.league_id}) failed: {e}")
