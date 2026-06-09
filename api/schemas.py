# api/schemas.py
from pydantic import BaseModel

class LeagueCreate(BaseModel):
    name: str
    season_year: int

class DrafterCreate(BaseModel):
    name: str
    league_id: int

class PickCreate(BaseModel):
    drafter_id: int
    team_id: int
    league_id: int
    pick_number: int
    is_flex: bool = False

# api/schemas.py — add this
class ResultCreate(BaseModel):
    sport_id: int
    team_id: int
    placement: int  # 1-8

class TennisResultCreate(BaseModel):
    sport_id: int
    player_name: str      # matched against teams table
    round_reached: int    # 4=R4, 5=QF, 6=SF, 7=F (winner gets round 8)