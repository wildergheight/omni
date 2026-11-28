# api/archive.py
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
# from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

import models
from database import get_db
from routes import is_admin, OMNI_PLACEMENT_POINTS, templates
from leagues import resolve_league
from season import retire_league

router = APIRouter()

PLACEMENT_LABELS = {
    1: "1st", 2: "2nd", 3: "3rd", 4: "4th",
    5: "5th", 6: "6th", 7: "7th", 8: "8th",
}


def build_snapshot(league: models.League, db: Session) -> dict:
    """
    Freezes the league's current standings AND every sport's top-8 results into
    a plain dict (stored as JSON). Nothing here writes to the live tables.

    Shape:
      {
        "standings": [{drafter, total_points, picks: [{team, sport, sport_abbrev,
                        placement, placement_label, points, is_flex}]}],
        "sports":    [{slug, name, season_year, results: [{team, placement,
                        placement_label, points, drafter}]}],
      }
    """
    # team_id -> drafter name within this league (first pick wins, like the live Sports page)
    drafter_by_team = {}
    for p in db.query(models.Pick).filter_by(league_id=league.id).all():
        drafter_by_team.setdefault(p.team_id, p.drafter.name)

    placed = {}        # team_id -> (placement, points) for every top-8 finisher
    sports_out = []

    for sport in db.query(models.Sport).filter_by(league_id=league.id).order_by(models.Sport.name).all():
        rows = db.query(models.Result).filter_by(sport_id=sport.id).all()

        if sport.slug == "tennis" and any(not r.is_finalized for r in rows):
            # Tennis not finalized yet: rank by slam points, same as the Finalize button
            ranked = sorted(rows, key=lambda r: r.points, reverse=True)[:8]
            final_rows = [
                (r, i, OMNI_PLACEMENT_POINTS[i]) for i, r in enumerate(ranked, start=1)
            ]
        else:
            kept = [r for r in rows if r.placement is not None]
            kept.sort(key=lambda r: (r.placement, -r.points))
            final_rows = [(r, r.placement, r.points) for r in kept]

        entries = []
        for r, placement, points in final_rows:
            placed[r.team_id] = (placement, points)
            entries.append({
                "team":            r.team.name,
                "placement":       placement,
                "placement_label": PLACEMENT_LABELS.get(placement, "—"),
                "points":          points,
                "drafter":         drafter_by_team.get(r.team_id),
            })

        sports_out.append({
            "slug":        sport.slug,
            "name":        sport.name,
            "season_year": sport.season_year,
            "results":     entries,
        })

    standings = []
    for drafter in db.query(models.Drafter).filter_by(league_id=league.id).all():
        total = 0.0
        pick_list = []
        for pick in drafter.picks:
            placement, points = placed.get(pick.team_id, (None, 0.0))
            total += points
            sport = pick.team.sport
            pick_list.append({
                "team":            pick.team.name,
                "sport":           sport.name,
                "sport_abbrev":    sport.name.split()[0][:3].upper(),
                "placement":       placement,
                "placement_label": PLACEMENT_LABELS.get(placement, ""),
                "points":          points,
                "is_flex":         pick.is_flex,
            })
        pick_list.sort(key=lambda p: (-p["points"], p["sport"]))
        standings.append({
            "drafter":      drafter.name,
            "total_points": total,
            "picks":        pick_list,
        })

    standings.sort(key=lambda s: s["total_points"], reverse=True)
    return {"standings": standings, "sports": sports_out}


# ── Admin ──

@router.get("/admin/archive", response_class=HTMLResponse)
def admin_archive_page(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    leagues = db.query(models.League).all()
    archives = (
        db.query(models.SeasonArchive)
        .order_by(models.SeasonArchive.archived_at.desc())
        .all()
    )
    current = resolve_league(request, db)
    return templates.TemplateResponse(request=request, name="admin_archive.html", context={
        "request":  request,
        "leagues":  leagues,
        "archives": archives,
        "selected_league_id": current.id if current else None,
        "active":   "admin",
    })


@router.post("/admin/archive")
def admin_create_archive(
    request: Request,
    league_id: int = Form(...),
    label: str = Form(""),
    retire: str = Form(""),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    league = db.query(models.League).filter_by(id=league_id).first()
    if not league:
        return RedirectResponse(url="/admin/archive", status_code=303)

    archive = models.SeasonArchive(
        league_id=league.id,
        label=label.strip() or f"{league.name} {league.season_year}",
        league_name=league.name,
        season_year=league.season_year,
        data=build_snapshot(league, db),
    )
    db.add(archive)
    db.commit()
    if retire:
        # hide the finished league and hand "default" to the newest remaining one
        retire_league(db, league)
        db.commit()
    return RedirectResponse(url=f"/history/{archive.id}", status_code=303)


@router.post("/admin/archive/{archive_id}/delete")
def admin_delete_archive(archive_id: int, request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    archive = db.query(models.SeasonArchive).filter_by(id=archive_id).first()
    if archive:
        db.delete(archive)
        db.commit()
    return RedirectResponse(url="/admin/archive", status_code=303)


# ── Public history pages ──

@router.get("/history", response_class=HTMLResponse)
def history_index(request: Request, db: Session = Depends(get_db)):
    archives = (
        db.query(models.SeasonArchive)
        .order_by(models.SeasonArchive.archived_at.desc())
        .all()
    )
    return templates.TemplateResponse(request=request, name="history.html", context={
        "request":  request,
        "archives": archives,
        "active":   "history",
    })


@router.get("/history/{archive_id}", response_class=HTMLResponse)
def history_season(archive_id: int, request: Request, db: Session = Depends(get_db)):
    archive = db.query(models.SeasonArchive).filter_by(id=archive_id).first()
    if not archive:
        return HTMLResponse("<h1>Archive not found</h1>", status_code=404)

    return templates.TemplateResponse(request=request, name="history_season.html", context={
        "request": request,
        "archive": archive,
        "data":    archive.data,
        "tab":     "standings",
        "active":  "history",
    })


@router.get("/history/{archive_id}/sports", response_class=HTMLResponse)
def history_sports(
    archive_id: int,
    request: Request,
    sport_slug: str = None,
    db: Session = Depends(get_db),
):
    archive = db.query(models.SeasonArchive).filter_by(id=archive_id).first()
    if not archive:
        return HTMLResponse("<h1>Archive not found</h1>", status_code=404)

    sports = archive.data["sports"]
    selected = None
    if sport_slug:
        selected = next((s for s in sports if s["slug"] == sport_slug), None)
    if not selected:
        # default to the first sport that has results
        selected = next((s for s in sports if s["results"]), sports[0] if sports else None)

    return templates.TemplateResponse(request=request, name="history_season.html", context={
        "request":  request,
        "archive":  archive,
        "data":     archive.data,
        "tab":      "sports",
        "sports":   sports,
        "selected": selected,
        "active":   "history",
    })