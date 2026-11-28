# api/season.py
"""Season lifecycle helpers: start a new season from an old one, retire a finished one."""
import models


def start_new_season(db, source: models.League, name: str, season_year: int):
    """
    Create a new league that is a copy of `source`:
      - every sport (season_year shifted by the same amount as the league's)
      - every team/player in those sports
      - every drafter (name + phone; they get fresh personal draft links)
    Picks, results and drafts are NOT copied. Returns (league, n_sports, n_teams, n_drafters).
    """
    delta = season_year - source.season_year
    league = models.League(name=name, season_year=season_year)
    db.add(league)
    db.flush()

    n_sports = n_teams = n_drafters = 0
    for sp in db.query(models.Sport).filter_by(league_id=source.id).order_by(models.Sport.id).all():
        new_sport = models.Sport(
            league_id=league.id, name=sp.name, slug=sp.slug,
            scoring_type=sp.scoring_type, season_year=sp.season_year + delta,
            is_complete=False,
        )
        db.add(new_sport)
        db.flush()
        n_sports += 1
        for t in db.query(models.Team).filter_by(sport_id=sp.id).order_by(models.Team.id).all():
            db.add(models.Team(name=t.name, sport_id=new_sport.id))
            n_teams += 1

    for d in db.query(models.Drafter).filter_by(league_id=source.id).order_by(models.Drafter.id).all():
        db.add(models.Drafter(name=d.name, league_id=league.id, phone=d.phone))
        n_drafters += 1

    db.commit()
    return league, n_sports, n_teams, n_drafters


def set_default_league(db, league: models.League):
    db.query(models.League).update({models.League.is_default: False})
    league.is_default = True


def retire_league(db, league: models.League):
    """Hide a finished league from the switcher and stop ingesting it. Data is kept."""
    league.is_archived = True
    if league.is_default:
        league.is_default = False
        nxt = (
            db.query(models.League)
            .filter(models.League.id != league.id, models.League.is_archived.is_(False))
            .order_by(models.League.id.desc())
            .first()
        )
        if nxt:
            nxt.is_default = True
