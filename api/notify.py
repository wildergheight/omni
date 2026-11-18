# api/notify.py
import os
from datetime import datetime, timedelta, timezone

import httpx

import models
from database import SessionLocal

LEAGUE_ID = 1

BOT_TOKEN          = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID            = os.getenv("TELEGRAM_CHAT_ID", "")
COMMISSIONER_PHONE = os.getenv("COMMISSIONER_PHONE", "")
SITE_URL           = os.getenv("SITE_URL", "").rstrip("/")
NOTIFY_ENABLED     = os.getenv("NOTIFY_ENABLED", "false").lower() == "true"

SMS_GATE_URL  = os.getenv("SMS_GATE_URL", "")
SMS_GATE_USER = os.getenv("SMS_GATE_USER", "")
SMS_GATE_PASS = os.getenv("SMS_GATE_PASS", "")

REMINDER_HOURS = 1
MAX_ATTEMPTS   = 3


def now_utc():
    return datetime.now(timezone.utc)


# ───────────────────────────── queueing ─────────────────────────────

def _pick_tail(drafter) -> str:
    if not SITE_URL:
        return ""
    return f" Pick here: {SITE_URL}/draft?d={drafter.access_token}"


def _queue_to_drafter(db, drafter, slot, kind: str, body: str):
    n = models.Notification(
        drafter_id=drafter.id, slot_id=slot.id, kind=kind,
        channel="sms", to_phone=drafter.phone, body=body,
    )
    if not drafter.phone:
        n.status = "skipped"
        n.last_error = "No phone number on file"
    db.add(n)
    return n


def queue_on_clock(db, draft, slot):
    d = slot.drafter
    body = (f"Omni Fantasy: you're on the clock! Round {slot.round}, pick {slot.pick_number}. "
            f"You have {draft.hours_per_pick} hours.{_pick_tail(d)}")
    return _queue_to_drafter(db, d, slot, "on_clock", body)


def queue_reminder(db, draft, slot):
    d = slot.drafter
    body = (f"Omni Fantasy: 1 hour left to make your pick "
            f"(round {slot.round}, pick {slot.pick_number}).{_pick_tail(d)}")
    return _queue_to_drafter(db, d, slot, "reminder", body)


def queue_overdue(db, draft, slot):
    d = slot.drafter
    body = (f"Omni Fantasy: your pick window is up (round {slot.round}, pick {slot.pick_number}). "
            f"Please pick as soon as you can.{_pick_tail(d)}")
    return _queue_to_drafter(db, d, slot, "overdue", body)


def queue_alert(db, slot, body: str):
    """Plain Telegram message to the commissioner (no SMS relay)."""
    db.add(models.Notification(
        drafter_id=None, slot_id=slot.id, kind="alert", channel="telegram", body=body,
    ))


# ───────────────────────────── delivery ─────────────────────────────

def _clean(s: str) -> str:
    # the Tasker side splits on "|", and newlines tend to break parsing
    return " ".join(str(s).replace("|", "-").split())


def _telegram_text(n) -> str:
    if n.channel == "telegram":
        return n.body
    return f"SMS|{n.to_phone}|{_clean(n.body)}"


def _telegram_send(text: str):
    r = httpx.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        json={"chat_id": CHAT_ID, "text": text},
        timeout=10,
    )
    data = r.json()
    if not (r.status_code == 200 and data.get("ok")):
        raise RuntimeError(data.get("description") or r.text[:200])


def _gateway_send(phone: str, text: str):
    r = httpx.post(
        SMS_GATE_URL,
        auth=(SMS_GATE_USER, SMS_GATE_PASS),
        json={"textMessage": {"text": text}, "phoneNumbers": [f"+1{phone}"]},
        timeout=15,
    )
    if not r.is_success:
        raise RuntimeError(f"SMS gateway {r.status_code}: {r.text[:200]}")


def send_one(n):
    """Try to deliver one Notification. Mutates it; the caller commits."""
    n.attempts = (n.attempts or 0) + 1
    force = n.kind == "test"   # test messages always go (they only ever reach the commissioner)

    # Don't text about a pick that has since been made
    if (not force and n.slot_id and n.slot is not None and n.slot.team_id is not None):
        n.status = "skipped"
        n.last_error = "Pick was already made"
        return

    if not force and not NOTIFY_ENABLED:
        n.status = "skipped"
        n.last_error = "Texting is off (NOTIFY_ENABLED is not true)"
        return

    if n.channel == "sms" and not n.to_phone:
        n.status = "skipped"
        n.last_error = "No phone number on file"
        return

    use_gateway = n.channel == "sms" and bool(SMS_GATE_URL)
    if not use_gateway and not (BOT_TOKEN and CHAT_ID):
        n.status = "failed"
        n.last_error = "Nothing configured to send with (SMS_GATE_URL or the Telegram settings)"
        return

    try:
        if use_gateway:
            _gateway_send(n.to_phone, n.body)
        else:
            _telegram_send(_telegram_text(n))
        n.status = "sent"
        n.sent_at = now_utc()
        n.last_error = None
    except Exception as e:
        n.last_error = str(e)[:300]
        n.status = "failed" if n.attempts >= MAX_ATTEMPTS else "pending"   # pending = retried next minute

def deliver_pending():
    """Send everything waiting in the outbox. Safe to call from several places at once."""
    db = SessionLocal()
    try:
        rows = (
            db.query(models.Notification)
            .filter(models.Notification.status == "pending")
            .order_by(models.Notification.id)
            .with_for_update(skip_locked=True)    # two callers never grab the same row
            .limit(20)
            .all()
        )
        for n in rows:
            send_one(n)
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"  notify: deliver_pending failed — {e}")
    finally:
        db.close()


# ───────────────────────────── scheduler tick ─────────────────────────────

def check_deadlines(db, draft):
    slot = next((s for s in draft.slots if s.team_id is None), None)
    if not slot:
        return
    now = now_utc()

    if slot.on_clock_at is None:        # safety net: someone's on the clock with no start time
        slot.on_clock_at = now
        queue_on_clock(db, draft, slot)
        return

    remaining = slot.on_clock_at + timedelta(hours=draft.hours_per_pick) - now

    if remaining.total_seconds() > 0:
        if (slot.reminder_sent_at is None
                and draft.hours_per_pick > REMINDER_HOURS
                and remaining <= timedelta(hours=REMINDER_HOURS)):
            queue_reminder(db, draft, slot)
            slot.reminder_sent_at = now
    elif slot.overdue_sent_at is None:
        queue_overdue(db, draft, slot)
        queue_alert(db, slot,
                    f"⏰ {slot.drafter.name} is overdue on round {slot.round}, pick {slot.pick_number}.")
        slot.overdue_sent_at = now


def run_draft_tick():
    """Runs every minute: queue any due reminders/overdue notices, then deliver the outbox."""
    db = SessionLocal()
    try:
        draft = (
            db.query(models.Draft)
            .filter_by(league_id=LEAGUE_ID, status="live")
            .with_for_update()                 # don't race a pick being made
            .first()
        )
        if draft:
            check_deadlines(db, draft)
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"  notify: tick failed — {e}")
    finally:
        db.close()
    deliver_pending()