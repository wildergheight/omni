# api/routes.py
from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi import APIRouter, Depends, HTTPException
from schemas import LeagueCreate, DrafterCreate, PickCreate, ResultCreate, TennisResultCreate
from sqlalchemy.orm import Session
from database import get_db
import models
from scoring import points_for_placement
from datetime import date
import os
from itsdangerous import URLSafeSerializer
from fastapi import Response, Form
from fastapi.responses import RedirectResponse

SECRET_KEY      = os.getenv("SECRET_KEY", "dev-secret")
ADMIN_PASSWORD  = os.getenv("ADMIN_PASSWORD", "changeme")
signer          = URLSafeSerializer(SECRET_KEY)

OMNI_PLACEMENT_POINTS = {1: 80, 2: 50, 3: 30, 4: 30, 5: 20, 6: 20, 7: 20, 8: 20}

def project_tennis_points(slam_pts: float, sport_id: int, team_id: int, db) -> float:
    """
    Given a player's current slam points, estimate their projected Omni points
    by ranking all tennis players and assigning placements.
    """
    from sqlalchemy import func
    all_results = db.query(models.Result).filter_by(sport_id=sport_id).all()
    if not all_results:
        return 0.0

    ranked = sorted(all_results, key=lambda r: r.points, reverse=True)
    for i, r in enumerate(ranked[:8], start=1):
        if r.team_id == team_id:
            return OMNI_PLACEMENT_POINTS[i]
    return 0.0

def is_admin(request: Request) -> bool:
    token = request.cookies.get("admin_token")
    if not token:
        return False
    try:
        signer.loads(token)
        return True
    except Exception:
        return False

SPORT_SCHEDULE = {
    "nhl": {
        "events": [
            {"name": "Stanley Cup Playoffs", "start": date(2027, 4, 19), "end": date(2027, 6, 15)},
        ]
    },
    "nba": {
        "events": [
            {"name": "NBA Playoffs", "start": date(2027, 4, 18), "end": date(2027, 6, 22)},
        ]
    },
    "mlb": {
        "events": [
            {"name": "MLB Playoffs", "start": date(2026, 10, 1), "end": date(2026, 10, 28)},
        ]
    },
    "nfl": {
        "events": [
            {"name": "NFL Playoffs", "start": date(2027, 1, 10), "end": date(2027, 1, 26)},
            {"name": "Super Bowl", "start": date(2027, 2, 7), "end": date(2027, 2, 7)},
        ]
    },
    "ncaam": {
        "events": [
            {"name": "March Madness", "start": date(2027, 3, 18), "end": date(2027, 4, 5)},
        ]
    },
    "cfb": {
        "events": [
            {"name": "CFB Playoff", "start": date(2026, 12, 20), "end": date(2027, 1, 19)},
        ]
    },
    "golf": {
        "events": [
            {"name": "Masters",           "start": date(2026, 4, 9),  "end": date(2026, 4, 12)},
            {"name": "PGA Championship",  "start": date(2026, 5, 14), "end": date(2026, 5, 17)},
            {"name": "US Open",           "start": date(2026, 6, 18), "end": date(2026, 6, 21)},
            {"name": "Open Championship", "start": date(2026, 7, 16), "end": date(2026, 7, 19)},
        ]
    },
    "tennis": {
        "events": [
            {"name": "Australian Open", "start": date(2026, 1, 12), "end": date(2026, 1, 25)},
            {"name": "French Open",     "start": date(2026, 5, 25), "end": date(2026, 6, 7)},
            {"name": "Wimbledon",       "start": date(2026, 6, 29), "end": date(2026, 7, 12)},
            {"name": "US Open",         "start": date(2026, 8, 31), "end": date(2026, 9, 13)},
        ]
    },
    "f1": {
        "events": [
            {"name": "F1 Season", "start": date(2026, 3, 15), "end": date(2026, 11, 22)},
        ]
    },
}

TENNIS_ROUND_POINTS = {4: 1, 5: 2, 6: 3, 7: 5, 8: 8}  # round → tennis points


router = APIRouter()

templates = Jinja2Templates(directory="templates")

# --- Frontend Pages ---

@router.get("/standings", response_class=HTMLResponse)
def standings_page(request: Request, db: Session = Depends(get_db)):
    league = db.query(models.League).filter_by(id=1).first()
    if not league:
        return HTMLResponse("<h1>No league found</h1>")

    drafters = db.query(models.Drafter).filter_by(league_id=1).all()
    standings = []

    for drafter in drafters:
        total_points = 0.0
        picks = []

        for pick in drafter.picks:
            result = db.query(models.Result).filter_by(team_id=pick.team_id).first()
            points = result.points if result else 0.0
            is_finalized = result.is_finalized if result else True
            
            # for unfinalized tennis, show projected Omni points instead of raw slam pts
            display_points = points
            if result and not is_finalized and pick.team.sport.slug == "tennis":
                display_points = project_tennis_points(points, pick.team.sport_id, pick.team_id, db)

            total_points += display_points

            if display_points <= 0:
                continue  # only show scoring picks on standings — full roster lives on the drafter page

            sport_name = pick.team.sport.name
            abbrev = sport_name.split()[0][:3].upper()

            picks.append({
                "team":         pick.team.name,
                "sport_abbrev": abbrev,
                "points":       display_points,
                "is_flex":      pick.is_flex,
                "is_complete":  pick.team.sport.is_complete,
                "is_finalized": is_finalized,
            })

        standings.append({
            "drafter":      drafter.name,
            "drafter_id":   drafter.id,
            "total_points": total_points,
            "picks":        picks,
        })

    standings.sort(key=lambda x: x["total_points"], reverse=True)

    context = {
        "request":   request,
        "league":    league,
        "standings": standings,
        "active":    "standings",
    }
    return templates.TemplateResponse(request=request, name="standings.html", context=context)

@router.get("/drafters/{drafter_id}", response_class=HTMLResponse)
def drafter_page(drafter_id: int, request: Request, db: Session = Depends(get_db)):
    drafter = db.query(models.Drafter).filter_by(id=drafter_id).first()
    if not drafter:
        return HTMLResponse("<h1>Drafter not found</h1>", status_code=404)

    league = db.query(models.League).filter_by(id=drafter.league_id).first()

    PLACEMENT_LABELS = {
        1: "1st", 2: "2nd", 3: "3rd", 4: "4th",
        5: "5th", 6: "6th", 7: "7th", 8: "8th",
    }

    total_points = 0.0
    picks = []

    for pick in drafter.picks:
        result = db.query(models.Result).filter_by(team_id=pick.team_id).first()
        points    = result.points    if result else 0.0
        placement = result.placement if result else None
        is_finalized = result.is_finalized if result else True


        # project tennis slam points to Omni points for display
        display_points = points
        if result and not is_finalized and pick.team.sport.slug == "tennis":
            display_points = project_tennis_points(points, pick.team.sport_id, pick.team_id, db)

        total_points += display_points

        picks.append({
            "team":            pick.team.name,
            "sport":           pick.team.sport.name,
            "is_flex":         pick.is_flex,
            "is_complete":     pick.team.sport.is_complete,
            "sport_status":  get_sport_status(pick.team.sport.slug, pick.team.sport.is_complete),
            "placement":       placement,
            "placement_label": PLACEMENT_LABELS.get(placement, ""),
            "points":          display_points,
            "is_finalized":    is_finalized,
        })

    # sort by points desc, then sport name
    picks.sort(key=lambda x: (-x["points"], x["sport"]))

    context = {
        "request":      request,
        "drafter":      drafter,
        "league":       league,
        "picks":        picks,
        "total_points": total_points,
        "active":       "drafters",
    }
    return templates.TemplateResponse(request=request, name="drafter.html", context=context)

@router.get("/drafters", response_class=HTMLResponse)
def drafters_page(request: Request, db: Session = Depends(get_db)):
    league       = db.query(models.League).filter_by(id=1).first()
    drafters_raw = db.query(models.Drafter).filter_by(league_id=1).all()

    drafters = []
    for drafter in drafters_raw:
        total = 0.0
        for pick in drafter.picks:
            result = db.query(models.Result).filter_by(team_id=pick.team_id).first()
            if not result:
                continue
            if not result.is_finalized and pick.team.sport.slug == "tennis":
                total += project_tennis_points(result.points, pick.team.sport_id, pick.team_id, db)
            else:
                total += result.points

        drafters.append({"id": drafter.id, "name": drafter.name, "total_points": total})

    drafters.sort(key=lambda x: x["total_points"], reverse=True)

    context = {
        "request":  request,
        "league":   league,
        "drafters": drafters,
        "active":   "drafters",
    }
    return templates.TemplateResponse(request=request, name="drafters.html", context=context)

@router.get("/schedule", response_class=HTMLResponse)
def schedule_page(request: Request, db: Session = Depends(get_db)):
    today = date.today()
    sports = db.query(models.Sport).order_by(models.Sport.name).all()
    sport_map = {s.slug: s for s in sports}

    schedule = []
    for slug, config in SPORT_SCHEDULE.items():
        sport = sport_map.get(slug)
        if not sport:
            continue

        for event in config["events"]:
            start = event["start"]
            end   = event["end"]

            if today < start:
                status = "upcoming"
            elif today > end:
                status = "complete"
            else:
                status = "live"

            schedule.append({
                "sport":       sport.name,
                "slug":        slug,
                "event":       event["name"],
                "start":       start,
                "end":         end,
                "status":      status,
                "is_complete": sport.is_complete,
            })

    # sort: live first, then upcoming by date, then complete
    order = {"live": 0, "upcoming": 1, "complete": 2}
    schedule.sort(key=lambda x: (order[x["status"]], x["start"]))

    context = {
        "request":  request,
        "schedule": schedule,
        "active":   "schedule",
    }
    return templates.TemplateResponse(request=request, name="schedule.html", context=context)

def get_sport_status(slug: str, is_complete: bool) -> str:
    """Derive season status from schedule dates."""
    if is_complete:
        return "complete"
    today = date.today()
    config = SPORT_SCHEDULE.get(slug, {})
    events = config.get("events", [])
    if not events:
        return "pending"
    season_start = min(e["start"] for e in events)
    season_end   = max(e["end"]   for e in events)
    if today < season_start:
        return "pending"
    elif today > season_end:
        return "complete"
    else:
        return "live"

@router.get("/sports", response_class=HTMLResponse)
def sports_page(request: Request, sport_slug: str = None, db: Session = Depends(get_db)):
    sports = db.query(models.Sport).order_by(models.Sport.name).all()
    if not sports:
        return templates.TemplateResponse(request=request, name="sports.html", context={
            "request": request, "sports": sports, "selected": None,
            "results": [], "active": "sports",
        })

    # default to first sport that has results, or first sport
    if not sport_slug:
        for s in sports:
            result = db.query(models.Result).filter_by(sport_id=s.id).first()
            if result:
                sport_slug = s.slug
                break
        if not sport_slug:
            sport_slug = sports[0].slug

    selected = db.query(models.Sport).filter_by(slug=sport_slug).first()
    sport_status = get_sport_status(selected.slug, selected.is_complete)

    sport_statuses = {s.slug: get_sport_status(s.slug, s.is_complete) for s in sports}

    # get results for selected sport, sorted by placement
    raw_results = (
        db.query(models.Result)
        .filter_by(sport_id=selected.id)
        .order_by(
            models.Result.placement.nulls_last(),
            models.Result.points.desc()
        )
        .all()
    )

    PLACEMENT_LABELS = {
        1: "1st", 2: "2nd", 3: "3rd", 4: "4th",
        5: "5th", 6: "6th", 7: "7th", 8: "8th",
    }

    results = []
    for result in raw_results:
        # find if any drafter picked this team in league 1
        pick = (
            db.query(models.Pick)
            .filter_by(team_id=result.team_id, league_id=1)
            .first()
        )
        drafter = None
        if pick:
            drafter = db.query(models.Drafter).filter_by(id=pick.drafter_id).first()

        results.append({
            "team":            result.team.name,
            "placement":       result.placement,
            "placement_label": PLACEMENT_LABELS.get(result.placement, "—"),
            "points":          result.points,
            "drafter":         drafter.name if drafter else None,
            "drafter_id":      drafter.id if drafter else None,
        })

        # Provisional "who drafted whom" list for bracket sports still in progress
    drafted_pending = []
    if selected.scoring_type.value == "bracket" and sport_status != "complete":
        placed_team_ids = {r.team_id for r in raw_results}
        picks = (
            db.query(models.Pick)
            .join(models.Team, models.Pick.team_id == models.Team.id)
            .filter(models.Pick.league_id == 1, models.Team.sport_id == selected.id)
            .all()
        )
        for p in picks:
            if p.team_id in placed_team_ids:
                continue
            drafted_pending.append({
                "team":       p.team.name.strip(),
                "drafter":    p.drafter.name,
                "drafter_id": p.drafter.id,
                "is_flex":    p.is_flex,
            })
        drafted_pending.sort(key=lambda x: x["team"].lower())

    context = {
        "request":  request,
        "sports":   sports,
        "selected": selected,
        "results":  results,
        "active":   "sports",
        "sport_status": sport_status,
        "sport_statuses": sport_statuses,
        "drafted_pending": drafted_pending,
    }
    return templates.TemplateResponse(request=request, name="sports.html", context=context)


# --- Backend API ---

@router.get("/api/sports")
def get_sports(db: Session = Depends(get_db)):
    return db.query(models.Sport).all()

@router.get("/api/sports/{slug}/teams")
def get_teams(slug: str, db: Session = Depends(get_db)):
    sport = db.query(models.Sport).filter_by(slug=slug).first()
    return db.query(models.Team).filter_by(sport_id=sport.id).all()

@router.get("/leagues")
def get_leagues(db: Session = Depends(get_db)):
    return db.query(models.League).all()

# --- Leagues ---

@router.post("/leagues")
def create_league(data: LeagueCreate, db: Session = Depends(get_db)):
    league = models.League(name=data.name, season_year=data.season_year)
    db.add(league)
    db.commit()
    db.refresh(league)
    return league

# --- Drafters ---

@router.post("/drafters")
def create_drafter(data: DrafterCreate, db: Session = Depends(get_db)):
    # make sure league exists
    league = db.query(models.League).filter_by(id=data.league_id).first()
    if not league:
        raise HTTPException(status_code=404, detail="League not found")
    
    drafter = models.Drafter(name=data.name, league_id=data.league_id)
    db.add(drafter)
    db.commit()
    db.refresh(drafter)
    return drafter

@router.get("/leagues/{league_id}/drafters")
def get_drafters(league_id: int, db: Session = Depends(get_db)):
    return db.query(models.Drafter).filter_by(league_id=league_id).all()

# --- Picks ---

@router.post("/picks")
def create_pick(data: PickCreate, db: Session = Depends(get_db)):
    # validate drafter and team exist
    drafter = db.query(models.Drafter).filter_by(id=data.drafter_id).first()
    team = db.query(models.Team).filter_by(id=data.team_id).first()
    if not drafter:
        raise HTTPException(status_code=404, detail="Drafter not found")
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")

    pick = models.Pick(
        drafter_id=data.drafter_id,
        team_id=data.team_id,
        league_id=data.league_id,
        pick_number=data.pick_number,
        is_flex=data.is_flex
    )
    db.add(pick)
    db.commit()
    db.refresh(pick)
    return pick

@router.get("/leagues/{league_id}/picks")
def get_picks(league_id: int, db: Session = Depends(get_db)):
    picks = (
        db.query(models.Pick)
        .filter_by(league_id=league_id)
        .order_by(models.Pick.pick_number)
        .all()
    )
    return picks

# --- Results ---

from ingest.runner import ingest_sport, ingest_all

@router.post("/ingest/{slug}")
def trigger_ingest(slug: str, db: Session = Depends(get_db)):
    ingest_sport(slug, db)
    return {"status": "done", "sport": slug}

@router.post("/ingest")
def trigger_ingest_all(db: Session = Depends(get_db)):
    ingest_all(db)
    return {"status": "done"}

@router.post("/results")
def create_result(data: ResultCreate, db: Session = Depends(get_db)):
    # validate placement range
    if data.placement < 1 or data.placement > 8:
        raise HTTPException(status_code=400, detail="Placement must be 1-8")

    # upsert — update if exists, create if not
    result = db.query(models.Result).filter_by(
        sport_id=data.sport_id,
        team_id=data.team_id
    ).first()

    points = points_for_placement(data.placement)

    if result:
        result.placement = data.placement
        result.points = points
    else:
        result = models.Result(
            sport_id=data.sport_id,
            team_id=data.team_id,
            placement=data.placement,
            points=points
        )
        db.add(result)

    db.commit()
    db.refresh(result)
    return result

@router.get("/sports/{slug}/results")
def get_results(slug: str, db: Session = Depends(get_db)):
    sport = db.query(models.Sport).filter_by(slug=slug).first()
    if not sport:
        raise HTTPException(status_code=404, detail="Sport not found")
    return db.query(models.Result).filter_by(sport_id=sport.id).all()

# --- Standings ---

@router.get("/leagues/{league_id}/standings")
def get_standings(league_id: int, db: Session = Depends(get_db)):
    league = db.query(models.League).filter_by(id=league_id).first()
    if not league:
        raise HTTPException(status_code=404, detail="League not found")

    drafters = db.query(models.Drafter).filter_by(league_id=league_id).all()

    standings = []

    for drafter in drafters:
        total_points = 0.0
        pick_details = []

        for pick in drafter.picks:
            # find if this team has a result recorded
            result = db.query(models.Result).filter_by(team_id=pick.team_id).first()

            points = result.points if result else 0.0
            total_points += points

            pick_details.append({
                "team": pick.team.name,
                "sport": pick.team.sport.name,
                "placement": result.placement if result else None,
                "points": points,
                "is_flex": pick.is_flex,
                "is_complete":   pick.team.sport.is_complete,
                "is_finalized":  result.is_finalized if result else True,
            })

        standings.append({
            "drafter": drafter.name,
            "total_points": total_points,
            "picks": pick_details,
        })

    # sort by total points descending
    standings.sort(key=lambda x: x["total_points"], reverse=True)

    return standings

# --- Delete routes ---

@router.delete("/drafters/{drafter_id}")
def delete_drafter(drafter_id: int, db: Session = Depends(get_db)):
    drafter = db.query(models.Drafter).filter_by(id=drafter_id).first()
    if not drafter:
        raise HTTPException(status_code=404, detail="Drafter not found")
    # cascade delete their picks too
    db.query(models.Pick).filter_by(drafter_id=drafter_id).delete()
    db.delete(drafter)
    db.commit()
    return {"deleted": "drafter", "id": drafter_id}

@router.delete("/leagues/{league_id}")
def delete_league(league_id: int, db: Session = Depends(get_db)):
    league = db.query(models.League).filter_by(id=league_id).first()
    if not league:
        raise HTTPException(status_code=404, detail="League not found")
    # cascade: picks → drafters → league
    drafters = db.query(models.Drafter).filter_by(league_id=league_id).all()
    for drafter in drafters:
        db.query(models.Pick).filter_by(drafter_id=drafter.id).delete()
    db.query(models.Drafter).filter_by(league_id=league_id).delete()
    db.delete(league)
    db.commit()
    return {"deleted": "league", "id": league_id}

@router.delete("/picks/{pick_id}")
def delete_pick(pick_id: int, db: Session = Depends(get_db)):
    pick = db.query(models.Pick).filter_by(id=pick_id).first()
    if not pick:
        raise HTTPException(status_code=404, detail="Pick not found")
    db.delete(pick)
    db.commit()
    return {"deleted": "pick", "id": pick_id}

@router.delete("/results")
def clear_results(sport_slug: str = None, db: Session = Depends(get_db)):
    """Clear all results, or just for one sport if slug provided."""
    if sport_slug:
        sport = db.query(models.Sport).filter_by(slug=sport_slug).first()
        if not sport:
            raise HTTPException(status_code=404, detail="Sport not found")
        db.query(models.Result).filter_by(sport_id=sport.id).delete()
        db.commit()
        return {"deleted": "results", "sport": sport_slug}
    else:
        db.query(models.Result).delete()
        db.commit()
        return {"deleted": "all results"}

@router.delete("/leagues/{league_id}/picks")
def clear_league_picks(league_id: int, db: Session = Depends(get_db)):
    """Wipe all picks for a league — useful before re-entering draft results."""
    db.query(models.Pick).filter_by(league_id=league_id).delete()
    db.commit()
    return {"deleted": "all picks", "league_id": league_id}

# --- Admin Stuff ---

@router.get("/admin/login", response_class=HTMLResponse)
def admin_login_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin_login.html", context={
        "request": request,
        "error": False,
    })


@router.post("/admin/login")
def admin_login(request: Request, response: Response, password: str = Form(...)):
    if password == ADMIN_PASSWORD:
        token = signer.dumps("admin")
        resp = RedirectResponse(url="/admin", status_code=303)
        resp.set_cookie("admin_token", token, httponly=True, max_age=86400 * 7)
        return resp
    return templates.TemplateResponse(request=request, name="admin_login.html", context={
        "request": request,
        "error": True,
    })


@router.get("/admin/logout")
def admin_logout():
    resp = RedirectResponse(url="/admin/login", status_code=303)
    resp.delete_cookie("admin_token")
    return resp


@router.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    sports  = db.query(models.Sport).order_by(models.Sport.name).all()
    leagues = db.query(models.League).all()
    drafters = db.query(models.Drafter).all()

    # tennis players for dropdown
    tennis_sport = db.query(models.Sport).filter_by(slug="tennis").first()
    tennis_players = []
    tennis_results = []
    if tennis_sport:
        tennis_players = (
            db.query(models.Team)
            .filter_by(sport_id=tennis_sport.id)
            .order_by(models.Team.name)
            .all()
        )
        raw = (
            db.query(models.Result)
            .filter_by(sport_id=tennis_sport.id)
            .order_by(models.Result.points.desc())
            .all()
        )
        tennis_results = [
            {"result_id": r.id, "name": r.team.name, "points": r.points}
            for r in raw
        ]

    context = {
        "request":  request,
        "sports":   sports,
        "leagues":  leagues,
        "drafters": drafters,
        "tennis_players": tennis_players,
        "tennis_results": tennis_results,
        "active":   "admin",
    }
    return templates.TemplateResponse(request=request, name="admin.html", context=context)


@router.post("/admin/ingest/{slug}")
def admin_ingest(slug: str, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    from ingest.runner import ingest_sport
    ingest_sport(slug, db)
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/admin/ingest-all")
def admin_ingest_all(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    from ingest.runner import ingest_all
    ingest_all(db)
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/admin/sports/{slug}/complete")
def admin_toggle_complete(slug: str, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    sport = db.query(models.Sport).filter_by(slug=slug).first()
    if sport:
        sport.is_complete = not sport.is_complete
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/admin/results/clear/{slug}")
def admin_clear_results(slug: str, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    sport = db.query(models.Sport).filter_by(slug=slug).first()
    if sport:
        db.query(models.Result).filter_by(sport_id=sport.id).delete()
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/admin/leagues")
def admin_create_league(
    request: Request,
    name: str = Form(...),
    season_year: int = Form(...),
    db: Session = Depends(get_db)
):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    league = models.League(name=name, season_year=season_year)
    db.add(league)
    db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/admin/drafters")
def admin_create_drafter(
    request: Request,
    name: str = Form(...),
    league_id: int = Form(...),
    db: Session = Depends(get_db)
):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    drafter = models.Drafter(name=name, league_id=league_id)
    db.add(drafter)
    db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/admin/drafters/{drafter_id}/delete")
def admin_delete_drafter(drafter_id: int, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    db.query(models.Pick).filter_by(drafter_id=drafter_id).delete()
    drafter = db.query(models.Drafter).filter_by(id=drafter_id).first()
    if drafter:
        db.delete(drafter)
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)

@router.get("/admin/drafters/{drafter_id}/picks", response_class=HTMLResponse)
def admin_drafter_picks(drafter_id: int, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    drafter  = db.query(models.Drafter).filter_by(id=drafter_id).first()
    if not drafter:
        return HTMLResponse("<h1>Drafter not found</h1>", status_code=404)

    league   = db.query(models.League).filter_by(id=drafter.league_id).first()
    sports   = db.query(models.Sport).order_by(models.Sport.name).all()

    # current picks with result info
    picks = []
    for pick in drafter.picks:
        result = db.query(models.Result).filter_by(team_id=pick.team_id).first()
        picks.append({
            "id":       pick.id,
            "team":     pick.team.name,
            "sport":    pick.team.sport.name,
            "slug":     pick.team.sport.slug,
            "is_flex":  pick.is_flex,
            "points":   result.points if result else 0,
        })

    picks.sort(key=lambda x: x["sport"])

    # teams grouped by sport for the add form
    teams_by_sport = {}
    for sport in sports:
        teams = db.query(models.Team).filter_by(sport_id=sport.id).order_by(models.Team.name).all()
        teams_by_sport[sport.slug] = {
            "name":  sport.name,
            "teams": teams,
        }

    context = {
        "request":        request,
        "drafter":        drafter,
        "league":         league,
        "picks":          picks,
        "teams_by_sport": teams_by_sport,
        "active":         "admin",
    }
    return templates.TemplateResponse(request=request, name="admin_picks.html", context=context)


@router.post("/admin/drafters/{drafter_id}/picks/add")
def admin_add_pick(
    drafter_id: int,
    request: Request,
    team_id: int = Form(...),
    is_flex: bool = Form(False),
    db: Session = Depends(get_db)
    
):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    drafter = db.query(models.Drafter).filter_by(id=drafter_id).first()
    if not drafter:
        return HTMLResponse("<h1>Drafter not found</h1>", status_code=404)

    # check not already picked
    existing = db.query(models.Pick).filter_by(
        league_id=drafter.league_id, team_id=team_id
    ).first()
    if not existing:
        # pick number = next in sequence
        pick_count = db.query(models.Pick).filter_by(drafter_id=drafter_id).count()
        pick = models.Pick(
            drafter_id=drafter_id,
            team_id=team_id,
            league_id=drafter.league_id,
            pick_number=pick_count + 1,
            is_flex=is_flex,
        )
        db.add(pick)
        db.commit()

    return RedirectResponse(url=f"/admin/drafters/{drafter_id}/picks", status_code=303)


@router.post("/admin/picks/{pick_id}/delete")
def admin_delete_pick(pick_id: int, request: Request, drafter_id: int = Form(...), db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    pick = db.query(models.Pick).filter_by(id=pick_id).first()
    if pick:
        db.delete(pick)
        db.commit()

    return RedirectResponse(url=f"/admin/drafters/{drafter_id}/picks", status_code=303)

@router.post("/admin/seed")
def admin_seed(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    import subprocess
    subprocess.run(["python", "seed.py"], cwd="/app")
    return RedirectResponse(url="/admin", status_code=303)

@router.post("/admin/tennis/result")
def admin_add_tennis_result(
    request: Request,
    slam: str = Form(...),
    team_id: int = Form(...),
    round_reached: int = Form(...),
    db: Session = Depends(get_db)
):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    sport = db.query(models.Sport).filter_by(slug="tennis").first()
    team  = db.query(models.Team).filter_by(id=team_id).first()
    if not sport or not team:
        return RedirectResponse(url="/admin", status_code=303)

    slam_pts = TENNIS_ROUND_POINTS.get(round_reached, 0)

    existing = db.query(models.Result).filter_by(
        sport_id=sport.id, team_id=team_id
    ).first()

    if existing:
        existing.points = round(existing.points + slam_pts, 4)
    else:
        existing = models.Result(
            sport_id=sport.id,
            team_id=team_id,
            points=slam_pts,
            placement=None,
        )
        db.add(existing)

    db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/admin/tennis/result/delete/{result_id}")
def admin_delete_tennis_result(result_id: int, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    result = db.query(models.Result).filter_by(id=result_id).first()
    if result:
        db.delete(result)
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/admin/tennis/finalize")
def admin_finalize_tennis(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    sport = db.query(models.Sport).filter_by(slug="tennis").first()
    if not sport:
        return RedirectResponse(url="/admin", status_code=303)

    results = (
        db.query(models.Result)
        .filter_by(sport_id=sport.id)
        .order_by(models.Result.points.desc())
        .all()
    )

    OMNI_POINTS = {1: 80, 2: 50, 3: 30, 4: 30, 5: 20, 6: 20, 7: 20, 8: 20}
    for i, result in enumerate(results[:8], start=1):
        result.placement = i
        result.points    = OMNI_POINTS[i]
        result.is_finalized = True

    db.commit()
    return RedirectResponse(url="/admin", status_code=303)