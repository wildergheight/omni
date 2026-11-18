# api/draft_routes.py
import random
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

import models
import notify
from database import SessionLocal, get_db
from routes import is_admin, templates

router = APIRouter()

COOKIE = "draft_token"


def _draft_tab_visible() -> bool:
    """Used by base.html to decide whether to show the Draft nav link."""
    db = SessionLocal()
    try:
        d = db.query(models.Draft).filter_by(league_id=LEAGUE_ID).first()
        return bool(d and d.visible)
    except Exception:
        return False
    finally:
        db.close()


templates.env.globals["draft_tab_visible"] = _draft_tab_visible

LEAGUE_ID = 1  # the rest of the site hardcodes league 1 too

ERRORS = {
    "order":  "Positions must be each number from 1 to the number of drafters, with no repeats.",
    "locked": "That can't be changed once the draft has started.",
    "picks":  "Picks have already been made, so the draft can't be reset.",
    "phone":  "Enter a 10-digit phone number (or leave blank to clear it).",
    "slots":  "Build the pick order first.",
    "nodraft": "Create the draft first.",
    "notlive":     "The draft isn't live right now.",
    "notyourturn": "It's not your turn. Someone may have picked just before you.",
    "badteam":     "That team doesn't exist.",
    "taken":       "That team was just taken. Pick another.",
    "coverage":    "That pick would leave you unable to cover every sport. Choose a sport you still need.",
    "nopicks":     "There are no picks to undo.",
    "link":        "That link isn't valid. Ask the commissioner for yours.",
    "noaccess":    "Open your personal link first so we know who you are.",
    "notest":   "Set COMMISSIONER_PHONE in .env to use the test button.",
    "testfail": "The test message failed. See the message log below for the error.",
}

OKS = {
    "test_sent": "Test message handed to Telegram. Check your phone.",
    "resent":    "Message queued to resend.",
    "cleared":   "Message log cleared.",
}


def back(error: str | None = None, ok: str | None = None):
    url = "/admin/draft"
    if error:
        url += f"?error={error}"
    elif ok:
        url += f"?ok={ok}"
    return RedirectResponse(url=url, status_code=303)

def get_draft(db: Session, lock: bool = False):
    q = db.query(models.Draft).filter_by(league_id=LEAGUE_ID)
    if lock:
        q = q.with_for_update()
    return q.first()


def current_order(draft) -> list[int]:
    """Round-1 drafter ids in pick order, from existing slots."""
    return [s.drafter_id for s in draft.slots if s.round == 1]


def regenerate_slots(draft, order_ids: list[int], db: Session):
    """Delete and rebuild all slots as a snake draft from the round-1 order."""
    db.query(models.DraftSlot).filter_by(draft_id=draft.id).delete()
    pick = 1
    for rnd in range(1, draft.rounds + 1):
        seq = order_ids if rnd % 2 == 1 else list(reversed(order_ids))
        for drafter_id in seq:
            db.add(models.DraftSlot(
                draft_id=draft.id, pick_number=pick, round=rnd, drafter_id=drafter_id,
            ))
            pick += 1


@router.get("/admin/draft", response_class=HTMLResponse)
def admin_draft_page(request: Request, error: str = None, ok: str = None, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    league = db.query(models.League).filter_by(id=LEAGUE_ID).first()
    if not league:
        return HTMLResponse("<h1>No league found</h1>")

    drafters = (
        db.query(models.Drafter).filter_by(league_id=LEAGUE_ID)
        .order_by(models.Drafter.id).all()
    )

    # safety net: backfill a token for any drafter created before the column existed
    changed = False
    for d in drafters:
        if not d.access_token:
            import secrets
            d.access_token = secrets.token_hex(6)
            changed = True
    if changed:
        db.commit()

    draft = get_draft(db)
    position = {}
    rounds = []
    if draft and draft.slots:
        by_round = {}
        for s in draft.slots:
            by_round.setdefault(s.round, []).append(s)
        rounds = [{"round": r, "slots": sl} for r, sl in sorted(by_round.items())]
        for i, s in enumerate(by_round[1], start=1):
            position[s.drafter_id] = i

    notifications = (
        db.query(models.Notification)
        .options(joinedload(models.Notification.drafter))
        .order_by(models.Notification.id.desc())
        .limit(50)
        .all()
    )

    context = {
        "request":  request,
        "league":   league,
        "draft":    draft,
        "drafters": drafters,
        "position": position,
        "rounds":   rounds,
        "error":    ERRORS.get(error),
        "active":   "admin",
        "ok":            OKS.get(ok),
        "notifications": notifications,
        "notify_enabled": notify.NOTIFY_ENABLED,
    }
    return templates.TemplateResponse(request=request, name="admin_draft.html", context=context)


@router.post("/admin/draft/settings")
def admin_draft_settings(
    request: Request,
    rounds: int = Form(...),
    hours_per_pick: int = Form(...),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    rounds = max(1, min(rounds, 30))
    hours_per_pick = max(1, min(hours_per_pick, 72))

    draft = get_draft(db)
    if not draft:
        db.add(models.Draft(league_id=LEAGUE_ID, rounds=rounds, hours_per_pick=hours_per_pick))
    else:
        draft.hours_per_pick = hours_per_pick          # fine to change while live
        if draft.status == "setup" and rounds != draft.rounds:
            draft.rounds = rounds
            if draft.slots:                            # keep the order, rebuild for new round count
                regenerate_slots(draft, current_order(draft), db)
    db.commit()
    return back()


@router.post("/admin/draft/order")
async def admin_draft_order(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    draft = get_draft(db)
    if not draft:
        return back("nodraft")
    if draft.status != "setup":
        return back("locked")

    drafters = db.query(models.Drafter).filter_by(league_id=LEAGUE_ID).all()
    form = await request.form()
    try:
        positions = {d.id: int(form.get(f"pos_{d.id}")) for d in drafters}
    except (TypeError, ValueError):
        return back("order")
    if sorted(positions.values()) != list(range(1, len(drafters) + 1)):
        return back("order")

    order_ids = sorted(positions, key=positions.get)
    regenerate_slots(draft, order_ids, db)
    db.commit()
    return back()


@router.post("/admin/draft/randomize")
def admin_draft_randomize(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    draft = get_draft(db)
    if not draft:
        return back("nodraft")
    if draft.status != "setup":
        return back("locked")

    ids = [d.id for d in db.query(models.Drafter).filter_by(league_id=LEAGUE_ID).all()]
    random.shuffle(ids)
    regenerate_slots(draft, ids, db)
    db.commit()
    return back()


@router.post("/admin/draft/visibility")
def admin_draft_visibility(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    draft = get_draft(db)
    if not draft:
        return back("nodraft")
    draft.visible = not draft.visible
    db.commit()
    return back()


@router.post("/admin/draft/start")
def admin_draft_start(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    draft = get_draft(db)
    if not draft:
        return back("nodraft")
    if not draft.slots:
        return back("slots")
    if draft.status != "setup":
        return back("locked")

    now = datetime.now(timezone.utc)
    draft.status = "live"
    draft.started_at = now
    draft.slots[0].on_clock_at = now
    notify.queue_on_clock(db, draft, draft.slots[0])
    db.commit()
    background.add_task(notify.deliver_pending)
    return back()


@router.post("/admin/draft/reset")
def admin_draft_reset(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    draft = get_draft(db)
    if draft:
        if any(s.team_id for s in draft.slots):
            return back("picks")
        db.delete(draft)   # slots are removed by the cascade
        db.commit()
    return back()


@router.post("/admin/drafters/{drafter_id}/phone")
def admin_drafter_phone(
    drafter_id: int,
    request: Request,
    phone: str = Form(""),
    db: Session = Depends(get_db),
):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")

    digits = re.sub(r"\D", "", phone)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if digits and len(digits) != 10:
        return back("phone")

    drafter = db.query(models.Drafter).filter_by(id=drafter_id).first()
    if drafter:
        drafter.phone = digits or None
        db.commit()
    return back()

# ───────────────────────── Phase 2: drafter-facing page ─────────────────────────

def get_viewer(request: Request, db: Session):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    return db.query(models.Drafter).filter_by(access_token=token, league_id=LEAGUE_ID).first()


def first_open(slots):
    return next((s for s in slots if s.team_id is None), None)


def fmt_duration(td) -> str:
    mins = int(td.total_seconds() // 60)
    if mins < 1:
        return "<1m"
    h, m = divmod(mins, 60)
    return f"{h}h {m}m" if h else f"{m}m"


def coverage(db: Session, draft, drafter_id: int):
    """Sports this drafter still has no team in, and how many unpicked slots they have left
    (including the one currently on the clock, if it's theirs)."""
    sports = db.query(models.Sport).order_by(models.Sport.name).all()
    covered = {
        sid for (sid,) in
        db.query(models.Team.sport_id)
        .join(models.Pick, models.Pick.team_id == models.Team.id)
        .filter(models.Pick.drafter_id == drafter_id, models.Pick.league_id == LEAGUE_ID)
    }
    needed = [s for s in sports if s.id not in covered]
    slots_left = (
        db.query(models.DraftSlot)
        .filter_by(draft_id=draft.id, drafter_id=drafter_id, team_id=None)
        .count()
    )
    return needed, slots_left


def recompute_flex(db: Session, drafter_id: int):
    """A drafter's first team in each sport is a regular pick; extras are flex."""
    picks = (
        db.query(models.Pick)
        .filter_by(drafter_id=drafter_id, league_id=LEAGUE_ID)
        .order_by(models.Pick.pick_number)
        .all()
    )
    seen = set()
    for p in picks:
        p.is_flex = p.team.sport_id in seen
        seen.add(p.team.sport_id)


def make_pick(db: Session, draft, team_id: int, acting_drafter_id: int | None):
    """Validate and record the next pick. Returns an error code, or None on success.
    acting_drafter_id=None means admin override (any drafter's turn). Caller commits."""
    if draft.status != "live":
        return "notlive"
    slot = first_open(draft.slots)
    if not slot:
        return "notlive"
    if acting_drafter_id is not None and slot.drafter_id != acting_drafter_id:
        return "notyourturn"

    team = db.get(models.Team, team_id)
    if not team:
        return "badteam"
    if db.query(models.Pick).filter_by(league_id=LEAGUE_ID, team_id=team_id).first():
        return "taken"

    # coverage rule: after this pick, the sports still needed must fit in the picks still left
    needed, slots_left = coverage(db, draft, slot.drafter_id)
    needed_after = [s for s in needed if s.id != team.sport_id]
    if len(needed_after) > slots_left - 1:
        return "coverage"

    now = datetime.now(timezone.utc)
    db.add(models.Pick(
        drafter_id=slot.drafter_id, team_id=team.id, league_id=LEAGUE_ID,
        pick_number=slot.pick_number, is_flex=False,
    ))
    db.flush()                       # autoflush is off, so flush before recompute
    recompute_flex(db, slot.drafter_id)

    slot.team_id = team.id
    slot.picked_at = now
    nxt = next((s for s in draft.slots if s.pick_number > slot.pick_number), None)
    if nxt:
        nxt.on_clock_at = now        # timer restarts for the next drafter
        notify.queue_on_clock(db, draft, nxt)
    else:
        draft.status = "complete"
    return None


@router.get("/draft", response_class=HTMLResponse)
def draft_page(
    request: Request,
    d: str = None,
    error: str = None,
    ok: str = None,
    db: Session = Depends(get_db),
):
    # Personal link: remember who this is, then clean the URL
    if d:
        drafter = db.query(models.Drafter).filter_by(access_token=d, league_id=LEAGUE_ID).first()
        resp = RedirectResponse(url="/draft" if drafter else "/draft?error=link", status_code=303)
        if drafter:
            resp.set_cookie(COOKIE, d, httponly=True, max_age=60 * 60 * 24 * 365, samesite="lax")
        return resp

    draft = get_draft(db)
    admin = is_admin(request)
    if not draft or (not draft.visible and not admin):
        return RedirectResponse(url="/standings")

    league = db.query(models.League).filter_by(id=LEAGUE_ID).first()
    viewer = get_viewer(request, db)

    slots = (
        db.query(models.DraftSlot)
        .options(
            joinedload(models.DraftSlot.drafter),
            joinedload(models.DraftSlot.team).joinedload(models.Team.sport),
        )
        .filter_by(draft_id=draft.id)
        .order_by(models.DraftSlot.pick_number)
        .all()
    )
    current = first_open(slots) if draft.status == "live" else None
    is_my_turn = bool(current and viewer and current.drafter_id == viewer.id)
    can_pick = bool(current and (is_my_turn or admin))
    picked_count = sum(1 for s in slots if s.team_id)

    deadline_iso = None
    if current and current.on_clock_at:
        deadline_iso = (current.on_clock_at + timedelta(hours=draft.hours_per_pick)).isoformat()

    # Pick list (replaces the Picks sheet)
    rows = []
    for s in slots:
        took = None
        if s.picked_at and s.on_clock_at:
            took = fmt_duration(s.picked_at - s.on_clock_at)
        rows.append({
            "round":       s.round,
            "pick_number": s.pick_number,
            "drafter":     s.drafter.name,
            "drafter_id":  s.drafter_id,
            "sport":       s.team.sport.slug.upper() if s.team else None,
            "team":        s.team.name.strip() if s.team else None,
            "picked_at":   s.picked_at.isoformat() if s.picked_at else None,
            "took":        took,
            "is_current":  bool(current and s.id == current.id),
        })

    # Teams grouped by sport, with who took them
    sports = db.query(models.Sport).order_by(models.Sport.name).all()
    teams = db.query(models.Team).order_by(models.Team.name).all()
    picks = (
        db.query(models.Pick)
        .options(
            joinedload(models.Pick.team).joinedload(models.Team.sport),
            joinedload(models.Pick.drafter),
        )
        .filter_by(league_id=LEAGUE_ID)
        .all()
    )
    taken_by = {p.team_id: p.drafter.name for p in picks}
    pool = {sp.id: {"slug": sp.slug, "name": sp.name, "teams": [], "left": 0} for sp in sports}
    for t in teams:
        if t.sport_id not in pool:
            continue
        taker = taken_by.get(t.id)
        pool[t.sport_id]["teams"].append({"id": t.id, "name": t.name.strip(), "taken_by": taker})
        if not taker:
            pool[t.sport_id]["left"] += 1

    # Rosters (replaces the Results sheet), in draft order
    drafters = db.query(models.Drafter).filter_by(league_id=LEAGUE_ID).all()
    order = [s.drafter_id for s in slots if s.round == 1]
    rank = {did: i for i, did in enumerate(order)}
    drafters.sort(key=lambda x: rank.get(x.id, 99))
    by_drafter = {x.id: [] for x in drafters}
    for p in sorted(picks, key=lambda p: (p.pick_number is None, p.pick_number or 0)):
        if p.drafter_id in by_drafter:
            by_drafter[p.drafter_id].append(p)
    rosters = []
    for x in drafters:
        plist = by_drafter[x.id]
        covered = {p.team.sport_id for p in plist}
        rosters.append({
            "name": x.name,
            "picks": [
                {"sport": p.team.sport.slug.upper(), "team": p.team.name.strip(), "is_flex": p.is_flex}
                for p in plist
            ],
            "remaining": [sp.slug.upper() for sp in sports if sp.id not in covered],
            "slots_left": sum(1 for s in slots if s.drafter_id == x.id and s.team_id is None),
        })
        # Pick-time stats (drafters see them once the draft is complete)
    show_stats = draft.status == "complete" or admin
    stats, stats_note = [], None
    if show_stats:
        limit = timedelta(hours=draft.hours_per_pick)
        by_drafter, longest = {}, None
        for s in slots:
            if s.picked_at and s.on_clock_at:
                took = s.picked_at - s.on_clock_at
                by_drafter.setdefault(s.drafter_id, []).append(took)
                if longest is None or took > longest[0]:
                    longest = (took, s)
        for x in drafters:
            ds = by_drafter.get(x.id)
            if not ds:
                continue
            avg = sum(ds, timedelta()) / len(ds)
            stats.append({
                "name":     x.name,
                "picks":    len(ds),
                "avg":      fmt_duration(avg),
                "longest":  fmt_duration(max(ds)),
                "shortest": fmt_duration(min(ds)),
                "overdue":  sum(1 for t in ds if t > limit),
                "avg_sec":  avg.total_seconds(),
            })
        stats.sort(key=lambda r: r["avg_sec"])     # fastest average first
        if longest:
            took, s = longest
            stats_note = (f"Longest single pick: {s.drafter.name}, round {s.round}, "
                          f"pick {s.pick_number} ({fmt_duration(took)})")
    # Pick form data for whoever is on the clock
    needed, slots_left, forced, options = [], 0, False, {}
    if can_pick:
        needed_sports, slots_left = coverage(db, draft, current.drafter_id)
        needed = [s.slug.upper() for s in needed_sports]
        forced = len(needed_sports) >= slots_left
        allowed = {s.id for s in needed_sports} if forced else None
        for sp in sports:
            if allowed is not None and sp.id not in allowed:
                continue
            avail = [{"id": t["id"], "name": t["name"]} for t in pool[sp.id]["teams"] if not t["taken_by"]]
            if avail:
                options[sp.slug] = {"name": sp.name, "teams": avail}

    context = {
        "request": request, "league": league, "draft": draft, "viewer": viewer,
        "is_admin": admin, "current": current, "is_my_turn": is_my_turn, "can_pick": can_pick,
        "deadline_iso": deadline_iso, "rows": rows, "pool": pool, "rosters": rosters,
        "needed": needed, "slots_left": slots_left, "forced": forced, "options": options,
        "version": f"{draft.status}:{picked_count}",
        "error": ERRORS.get(error), "ok": bool(ok), "active": "draft",
        "show_stats": show_stats, "stats": stats, "stats_note": stats_note,
    }
    return templates.TemplateResponse(request=request, name="draft.html", context=context)


@router.get("/draft/state")
def draft_state(db: Session = Depends(get_db)):
    """Tiny endpoint the page polls to know when to refresh."""
    draft = get_draft(db)
    if not draft:
        return JSONResponse({"version": "none"})
    picked = (
        db.query(models.DraftSlot)
        .filter(models.DraftSlot.draft_id == draft.id, models.DraftSlot.team_id.isnot(None))
        .count()
    )
    return JSONResponse({"version": f"{draft.status}:{picked}"})


@router.post("/draft/pick")
def draft_pick(request: Request, background: BackgroundTasks,
               team_id: int = Form(...), db: Session = Depends(get_db)):
    admin = is_admin(request)
    viewer = get_viewer(request, db)
    if not admin and not viewer:
        return RedirectResponse(url="/draft?error=noaccess", status_code=303)

    draft = get_draft(db, lock=True)       # row lock: picks are processed one at a time
    if not draft or (not draft.visible and not admin):
        return RedirectResponse(url="/standings", status_code=303)

    err = make_pick(db, draft, team_id, None if admin else viewer.id)
    if err:
        db.rollback()
        return RedirectResponse(url=f"/draft?error={err}", status_code=303)
    try:
        db.commit()
    except IntegrityError:                 # backstop: the unique (league, team) constraint
        db.rollback()
        return RedirectResponse(url="/draft?error=taken", status_code=303)
    background.add_task(notify.deliver_pending)
    return RedirectResponse(url="/draft?ok=1", status_code=303)


@router.post("/admin/draft/undo")
def admin_draft_undo(request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    draft = get_draft(db, lock=True)
    if not draft:
        return back("nodraft")

    done = [s for s in draft.slots if s.team_id is not None]
    if not done:
        return back("nopicks")
    last = done[-1]
    now = datetime.now(timezone.utc)

    db.query(models.Pick).filter_by(
        league_id=LEAGUE_ID, team_id=last.team_id, drafter_id=last.drafter_id
    ).delete()

    nxt = next((s for s in draft.slots if s.pick_number > last.pick_number), None)
    if nxt:
        nxt.on_clock_at = None
        nxt.reminder_sent_at = None
        nxt.overdue_sent_at = None

    last.team_id = None
    last.picked_at = None
    last.on_clock_at = now                 # they get a fresh window
    last.reminder_sent_at = None
    last.overdue_sent_at = None
    draft.status = "live"

    db.flush()
    recompute_flex(db, last.drafter_id)
    notify.queue_on_clock(db, draft, last)     # they're back on the clock
    db.commit()
    background.add_task(notify.deliver_pending)
    return back()

@router.get("/draft/logout")
def draft_logout():
    resp = RedirectResponse(url="/draft", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp

@router.post("/admin/draft/test-message")
def admin_test_message(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    if not notify.COMMISSIONER_PHONE:
        return back("notest")

    n = models.Notification(
        kind="test", channel="sms", to_phone=notify.COMMISSIONER_PHONE,
        body="Omni Fantasy test message. If this arrived as a text, the relay works.",
    )
    db.add(n)
    db.flush()
    notify.send_one(n)
    db.commit()
    return back(ok="test_sent") if n.status == "sent" else back("testfail")


@router.post("/admin/draft/messages/{notification_id}/resend")
def admin_resend_message(notification_id: int, request: Request, background: BackgroundTasks,
                         db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    n = db.get(models.Notification, notification_id)
    if n:
        db.add(models.Notification(
            drafter_id=n.drafter_id, slot_id=n.slot_id, kind=n.kind, channel=n.channel,
            # use the drafter's current number, so fixing a missing/wrong phone and resending works
            to_phone=(n.drafter.phone if n.drafter else n.to_phone),
            body=n.body,
        ))
        db.commit()
        background.add_task(notify.deliver_pending)
    return back(ok="resent")

@router.post("/admin/draft/messages/clear")
def admin_clear_messages(request: Request, db: Session = Depends(get_db)):
    if not is_admin(request):
        return RedirectResponse(url="/admin/login")
    db.query(models.Notification).filter(
        models.Notification.status != "pending"
    ).delete(synchronize_session=False)
    db.commit()
    return back(ok="cleared")