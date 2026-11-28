# api/admin_seasons.py
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

import models
from database import get_db
from leagues import resolve_league
from routes import is_admin, templates, admin_redirect
from season import start_new_season, set_default_league, retire_league

router = APIRouter()


def _login():
    return RedirectResponse(url="/admin/login")


# ── League actions ──

@router.post("/admin/leagues/start-season")
def admin_start_season(
    request: Request,
    source_league_id: int = Form(...),
    name: str = Form(...),
    season_year: int = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return _login()

    source = db.get(models.League, source_league_id)
    name = name.strip()
    if not source or not name:
        return admin_redirect(source_league_id, "Pick a source league and give the new league a name.", "error")

    # guard against a double-click creating two copies
    dup = db.query(models.League).filter_by(name=name, season_year=season_year).first()
    if dup:
        return admin_redirect(dup.id, f"A league named '{name}' for {season_year} already exists.", "error")

    league, n_sports, n_teams, n_drafters = start_new_season(db, source, name, season_year)
    return admin_redirect(
        league.id,
        f"Created '{league.name}': copied {n_sports} sports, {n_teams} teams and {n_drafters} drafters "
        f"from '{source.name}'. Drafters have new personal links.",
    )


@router.post("/admin/leagues/{league_id}/default")
def admin_make_default(league_id: int, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return _login()
    league = db.get(models.League, league_id)
    if league and not league.is_archived:
        set_default_league(db, league)
        db.commit()
        return admin_redirect(league.id, f"'{league.name}' is now the default league.")
    return admin_redirect(league_id, "Can't make a retired league the default.", "error")


@router.post("/admin/leagues/{league_id}/retire")
def admin_toggle_retired(league_id: int, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return _login()
    league = db.get(models.League, league_id)
    if not league:
        return admin_redirect(None, "League not found.", "error")
    if league.is_archived:
        league.is_archived = False
        msg = f"'{league.name}' is active again."
    else:
        retire_league(db, league)
        msg = f"'{league.name}' retired: hidden from the switcher, no longer ingested."
    db.commit()
    return admin_redirect(league.id, msg)


@router.post("/admin/sports/{sport_id}/season")
def admin_set_sport_season(
    sport_id: int,
    request: Request,
    season_year: int = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return _login()
    sport = db.get(models.Sport, sport_id)
    if not sport:
        return admin_redirect(None, "Sport not found.", "error")
    sport.season_year = season_year
    db.commit()
    return admin_redirect(sport.league_id, f"{sport.name} season set to {season_year}.")


# ── Team editor ──

def _team_usage(db: Session, team_ids: list[int]):
    """team_id -> short reason it can't be removed (a pick, a draft slot, or results)."""
    used = {}
    if not team_ids:
        return used
    for p in db.query(models.Pick).filter(models.Pick.team_id.in_(team_ids)).all():
        used[p.team_id] = f"drafted by {p.drafter.name}"
    for s in db.query(models.DraftSlot).filter(models.DraftSlot.team_id.in_(team_ids)).all():
        used.setdefault(s.team_id, "used in the draft")
    for r in db.query(models.Result).filter(models.Result.team_id.in_(team_ids)).all():
        used.setdefault(r.team_id, "has results")
    return used


@router.get("/admin/teams", response_class=HTMLResponse)
def admin_teams_page(
    request: Request,
    notice: str = None,
    kind: str = "ok",
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return _login()

    league = resolve_league(request, db)
    if not league:
        return admin_redirect(None, "Create a league first.", "error")

    sports = (
        db.query(models.Sport).filter_by(league_id=league.id).order_by(models.Sport.name).all()
    )
    data = []
    for sp in sports:
        teams = db.query(models.Team).filter_by(sport_id=sp.id).order_by(models.Team.name).all()
        usage = _team_usage(db, [t.id for t in teams])
        data.append({
            "sport": sp,
            "teams": [{"id": t.id, "name": t.name.strip(), "used": usage.get(t.id)} for t in teams],
        })

    return templates.TemplateResponse(request=request, name="admin_teams.html", context={
        "request": request, "league": league, "data": data,
        "notice": notice, "kind": kind, "active": "admin",
    })


@router.post("/admin/teams/add")
def admin_add_teams(
    request: Request,
    sport_id: int = Form(...),
    names: str = Form(""),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return _login()

    sport = db.get(models.Sport, sport_id)
    if not sport:
        return admin_redirect(None, "Sport not found.", "error")

    existing = {
        t.name.strip().lower()
        for t in db.query(models.Team).filter_by(sport_id=sport.id).all()
    }
    added, skipped = [], []
    for raw in names.splitlines():
        name = raw.strip()
        if not name:
            continue
        if name.lower() in existing:
            skipped.append(name)
            continue
        db.add(models.Team(name=name, sport_id=sport.id))
        existing.add(name.lower())
        added.append(name)
    db.commit()

    msg = f"{sport.name}: added {len(added)}"
    if skipped:
        msg += f", skipped {len(skipped)} already present"
    return _teams_redirect(sport.league_id, msg)


@router.post("/admin/teams/{team_id}/delete")
def admin_delete_team(team_id: int, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return _login()

    team = db.get(models.Team, team_id)
    if not team:
        return admin_redirect(None, "Team not found.", "error")

    league_id = team.sport.league_id
    reason = _team_usage(db, [team.id]).get(team.id)
    if reason:
        return _teams_redirect(league_id, f"Can't remove {team.name.strip()}: {reason}.", "error")

    name = team.name.strip()
    db.delete(team)
    db.commit()
    return _teams_redirect(league_id, f"Removed {name}.")


def _teams_redirect(league_id: int, notice: str, kind: str = "ok"):
    from urllib.parse import urlencode
    qs = urlencode({"league": league_id, "notice": notice, "kind": kind})
    return RedirectResponse(url=f"/admin/teams?{qs}", status_code=303)
