# api/models.py
from sqlalchemy import Column, Integer, String, Float, Boolean, ForeignKey, Enum
from sqlalchemy.orm import relationship
import enum
from database import Base


class ScoringType(enum.Enum):
    bracket  = "bracket"   # NFL, NHL, NBA, MLB, MLS, PWHL, UFL — standard playoff bracket
    golf     = "golf"      # aggregate across 4 majors
    tennis   = "tennis"    # aggregate across 4 grand slams
    f1       = "f1"        # cumulative season standings


class Sport(Base):
    __tablename__ = "sports"

    id           = Column(Integer, primary_key=True)
    name         = Column(String, nullable=False)          # e.g. "NHL", "Golf (PGA)"
    slug         = Column(String, unique=True, nullable=False)  # e.g. "nhl", "golf"
    scoring_type = Column(Enum(ScoringType), nullable=False)
    season_year  = Column(Integer, nullable=False)         # e.g. 2026
    is_complete  = Column(Boolean, default=False)          # flip when results are final

    teams   = relationship("Team", back_populates="sport")
    results = relationship("Result", back_populates="sport")


class Team(Base):
    __tablename__ = "teams"

    id       = Column(Integer, primary_key=True)
    name     = Column(String, nullable=False)              # e.g. "San Jose Sharks"
    sport_id = Column(Integer, ForeignKey("sports.id"), nullable=False)

    sport   = relationship("Sport", back_populates="teams")
    picks   = relationship("Pick", back_populates="team")
    results = relationship("Result", back_populates="team")


class League(Base):
    __tablename__ = "leagues"

    id          = Column(Integer, primary_key=True)
    name        = Column(String, nullable=False)           # e.g. "The Boys 2026"
    season_year = Column(Integer, nullable=False)

    drafters = relationship("Drafter", back_populates="league")


class Drafter(Base):
    __tablename__ = "drafters"

    id        = Column(Integer, primary_key=True)
    name      = Column(String, nullable=False)
    league_id = Column(Integer, ForeignKey("leagues.id"), nullable=False)

    league = relationship("League", back_populates="drafters")
    picks  = relationship("Pick", back_populates="drafter")


class Pick(Base):
    __tablename__ = "picks"

    id          = Column(Integer, primary_key=True)
    drafter_id  = Column(Integer, ForeignKey("drafters.id"), nullable=False)
    team_id     = Column(Integer, ForeignKey("teams.id"), nullable=False)
    league_id   = Column(Integer, ForeignKey("leagues.id"), nullable=False)
    pick_number = Column(Integer)                          # draft order
    is_flex     = Column(Boolean, default=False)           # True = flex pick

    drafter = relationship("Drafter", back_populates="picks")
    team    = relationship("Team", back_populates="picks")


class Result(Base):
    """
    Final placement for a team in a sport for the season.
    Placement 1-8 earns points. Placement=None means didn't finish top 8.
    
    Points awarded:
      1st: 80  |  2nd: 50  |  3rd-4th: 30  |  5th-8th: 20
    
    If a team with no Pick finishes top 8, it 'steals' those points —
    we record the result but no drafter benefits.
    """
    __tablename__ = "results"

    id          = Column(Integer, primary_key=True)
    sport_id    = Column(Integer, ForeignKey("sports.id"), nullable=False)
    team_id     = Column(Integer, ForeignKey("teams.id"), nullable=False)
    placement   = Column(Integer)                          # 1-8, NULL if didn't place
    points      = Column(Float, default=0.0)               # computed and stored

    sport = relationship("Sport", back_populates="results")
    team  = relationship("Team", back_populates="results")
    is_finalized = Column(Boolean, default=False)