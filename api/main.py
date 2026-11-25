# api/main.py
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from database import engine, Base, SessionLocal
from apscheduler.schedulers.background import BackgroundScheduler
import models
import os
from routes import router
from notify import run_draft_tick
from draft_routes import router as draft_router
from archive import router as archive_router

# This creates all tables on startup if they don't exist yet
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Omni Fantasy")
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(router)
app.include_router(draft_router)
app.include_router(archive_router)


@app.get("/")
def root():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/standings")

# ── Scheduler ──
def run_ingest():
    db = SessionLocal()
    try:
        from ingest.runner import ingest_all
        ingest_all(db)
    except Exception as e:
        print(f"Scheduled ingest failed: {e}")
    finally:
        db.close()

scheduler = BackgroundScheduler()
if os.getenv("ENABLE_SCHEDULER", "true").lower() == "true":
    scheduler.add_job(run_ingest, "cron", hour="*/6")
scheduler.add_job(run_draft_tick, "interval", minutes=1, max_instances=1, coalesce=True)
scheduler.start()

@app.on_event("shutdown")
def shutdown_scheduler():
    if scheduler.running:
        scheduler.shutdown()