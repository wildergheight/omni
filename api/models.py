# api/models.py
import secrets
from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Float, Boolean, ForeignKey, Enum, DateTime, UniqueConstraint, JSON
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

    __table_args__ = (UniqueConstraint("league_id", "slug", name="uq_sports_league_slug"),)

    id           = Column(Integer, primary_key=True)
    league_id    = Column(Integer, ForeignKey("leagues.id"), nullable=False)  # each league owns its sports
    name         = Column(String, nullable=False)          # e.g. "NHL", "Golf (PGA)"
    slug         = Column(String, nullable=False)          # e.g. "nhl", "golf" (unique per league)
    scoring_type = Column(Enum(ScoringType), nullable=False)
    season_year  = Column(Integer, nullable=False)         # e.g. 2026
    is_complete  = Column(Boolean, default=False)          # flip when results are final

    league  = relationship("League", back_populates="sports")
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
    is_default  = Column(Boolean, nullable=False, default=False)   # the league shown when none is chosen
    is_archived = Column(Boolean, nullable=False, default=False)   # hidden from the league switcher

    drafters = relationship("Drafter", back_populates="league")
    sports   = relationship("Sport", back_populates="league")


class Drafter(Base):
    __tablename__ = "drafters"

    id        = Column(Integer, primary_key=True)
    name      = Column(String, nullable=False)
    league_id = Column(Integer, ForeignKey("leagues.id"), nullable=False)

    league = relationship("League", back_populates="drafters")
    picks  = relationship("Pick", back_populates="drafter")

    phone        = Column(String)   # 10 digits, used for draft texts
    access_token = Column(String, unique=True, default=lambda: secrets.token_hex(6))


class Pick(Base):
    __tablename__ = "picks"
    __table_args__ = (UniqueConstraint("league_id", "team_id", name="uq_picks_league_team"),)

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

class Draft(Base):
    __tablename__ = "drafts"

    id             = Column(Integer, primary_key=True)
    league_id      = Column(Integer, ForeignKey("leagues.id"), nullable=False, unique=True)
    status         = Column(String, nullable=False, default="setup")  # setup | live | complete
    rounds         = Column(Integer, nullable=False, default=12)
    hours_per_pick = Column(Integer, nullable=False, default=8)
    visible        = Column(Boolean, nullable=False, default=False)   # show/hide the Draft tab
    started_at     = Column(DateTime(timezone=True))

    slots = relationship("DraftSlot", order_by="DraftSlot.pick_number",
                         cascade="all, delete-orphan")


class DraftSlot(Base):
    __tablename__ = "draft_slots"
    __table_args__ = (UniqueConstraint("draft_id", "pick_number", name="uq_slot_draft_pick"),)

    id          = Column(Integer, primary_key=True)
    draft_id    = Column(Integer, ForeignKey("drafts.id"), nullable=False)
    pick_number = Column(Integer, nullable=False)
    round       = Column(Integer, nullable=False)
    drafter_id  = Column(Integer, ForeignKey("drafters.id"), nullable=False)
    team_id     = Column(Integer, ForeignKey("teams.id"))        # NULL until picked
    on_clock_at      = Column(DateTime(timezone=True))
    picked_at        = Column(DateTime(timezone=True))
    reminder_sent_at = Column(DateTime(timezone=True))           # phase 3
    overdue_sent_at  = Column(DateTime(timezone=True))           # phase 3

    drafter = relationship("Drafter")
    team    = relationship("Team")

class Notification(Base):
    """Outbox + log of every message the site tries to send."""
    __tablename__ = "notifications"

    id         = Column(Integer, primary_key=True)
    created_at = Column(DateTime(timezone=True), nullable=False,
                        default=lambda: datetime.now(timezone.utc))
    drafter_id = Column(Integer, ForeignKey("drafters.id", ondelete="SET NULL"))  # NULL = commissioner
    slot_id    = Column(Integer, ForeignKey("draft_slots.id", ondelete="SET NULL"))
    kind       = Column(String, nullable=False)    # on_clock | reminder | overdue | alert | test
    channel    = Column(String, nullable=False, default="sms")   # sms | telegram
    to_phone   = Column(String)
    body       = Column(String, nullable=False)
    status     = Column(String, nullable=False, default="pending")  # pending | sent | failed | skipped
    attempts   = Column(Integer, nullable=False, default=0)
    last_error = Column(String)
    sent_at    = Column(DateTime(timezone=True))

    drafter = relationship("Drafter")
    slot    = relationship("DraftSlot")

class SeasonArchive(Base):
    __tablename__ = "season_archives"

    id          = Column(Integer, primary_key=True)
    league_id   = Column(Integer)  # no FK on purpose, so an archive survives league deletion
    label       = Column(String, nullable=False)
    league_name = Column(String, nullable=False)
    season_year = Column(Integer, nullable=False)
    archived_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    data        = Column(JSON, nullable=False)


class AppSetting(Base):
    """Small site-wide settings editable from the admin pages (e.g. the phone relay address)."""
    __tablename__ = "app_settings"

    key        = Column(String, primary_key=True)
    value      = Column(String)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc),
                        onupdate=lambda: datetime.now(timezone.utc))
