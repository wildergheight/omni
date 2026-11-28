# api/leagues.py
"""
Which league is this request about?

Order: ?league=ID in the URL  ->  the remembered choice (cookie)  ->  the league
flagged is_default  ->  the oldest league that isn't archived  ->  any league.
main.py's middleware stores the ?league= choice in the cookie.
"""
from fastapi import Request
from sqlalchemy.orm import Session

import models
from database import SessionLocal

LEAGUE_COOKIE = "omni_league"


def _league_by_id(db: Session, raw):
    try:
        return db.get(models.League, int(raw))
    except (TypeError, ValueError):
        return None


def default_league(db: Session):
    q = db.query(models.League).order_by(models.League.id)
    return (
        q.filter_by(is_default=True, is_archived=False).first()
        or q.filter_by(is_archived=False).first()
        or q.first()
    )


def resolve_league(request: Request, db: Session):
    """The league a page should show, or None if there are no leagues at all."""
    league = _league_by_id(db, request.query_params.get("league"))
    if not league:
        league = _league_by_id(db, request.cookies.get(LEAGUE_COOKIE))
    return league or default_league(db)


def league_choices(current_id=None) -> list[dict]:
    """For the switcher in base.html: every unarchived league, plus the one being viewed."""
    db = SessionLocal()
    try:
        rows = db.query(models.League).order_by(models.League.id).all()
        return [
            {"id": l.id, "name": l.name}
            for l in rows
            if not l.is_archived or l.id == current_id
        ]
    except Exception:
        return []
    finally:
        db.close()
