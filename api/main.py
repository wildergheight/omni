# api/main.py
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from database import engine, Base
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