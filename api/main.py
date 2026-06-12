# api/main.py
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from database import engine, Base, SessionLocal
from apscheduler.schedulers.background import BackgroundScheduler
import models
from routes import router

# This creates all tables on startup if they don't exist yet
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Omni Fantasy")
app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(router)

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
scheduler.add_job(run_ingest, "cron", hour="*/6")  # every 6 hours
scheduler.start()

@app.on_event("shutdown")
def shutdown_scheduler():
    scheduler.shutdown()