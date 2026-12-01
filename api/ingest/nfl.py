# api/ingest/nfl.py
import httpx
from datetime import date, timedelta

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"

# Round numbers (same meaning as the other bracket sports):
#   1 wild card (losers finish outside the top 8, so not scored)
#   2 divisional round     -> losers share 5th-8th
#   3 conference champs    -> both losers get 3rd
#   4 Super Bowl           -> winner 1st, loser 2nd
LOSER_PLACEMENT = {2: 5, 3: 3, 4: 2}

# ESPN numbers the postseason weeks 1 wild card, 2 divisional, 3 conference championships,
# 4 Pro Bowl, 5 Super Bowl. Only used if a game's label isn't recognised.
WEEK_TO_ROUND = {1: 1, 2: 2, 3: 3, 5: 4}


def detect_round(notes: list, week: int | None = None) -> int | None:
    """Which playoff round a game belongs to, from its ESPN label (e.g. 'AFC Divisional Playoffs')."""
    for note in notes or []:
        text = note.get("headline", "") if isinstance(note, dict) else str(note)
        text = text.lower()
        if "super bowl" in text:
            return 4
        if "championship" in text:
            return 3
        if "divisional" in text:
            return 2
        if "wild card" in text or "wild-card" in text:
            return 1
    return WEEK_TO_ROUND.get(week)


HEADERS = {"User-Agent": "Mozilla/5.0"}
last_strategy = None          # which way of asking ESPN worked last time (shown by espn_check)


def _get(params: dict) -> list:
    r = httpx.get(SCOREBOARD, params=params, headers=HEADERS, timeout=10)
    r.raise_for_status()
    return r.json().get("events", [])


def _is_postseason(event: dict, espn_season: int) -> bool:
    """Postseason game of the season we asked for (guards against ESPN answering for a different season)."""
    season = event.get("season") or {}
    if season.get("type") not in (None, 3):
        return False
    if season.get("year") not in (None, espn_season):
        return False
    return True


def _by_week(espn_season: int, start: date, end: date) -> list:
    """4 requests: one per scored postseason week (1 wild card, 2 divisional, 3 conference, 5 Super Bowl)."""
    events = []
    for week in (1, 2, 3, 5):
        events += _get({"seasontype": 3, "week": week, "dates": espn_season, "limit": 100})
    return events


def _by_range(espn_season: int, start: date, end: date) -> list:
    """1 request for the whole window. ESPN rejects a date RANGE combined with season/seasontype (HTTP 400),
    so none are sent here; the postseason games are picked out afterwards."""
    return _get({"dates": f"{start:%Y%m%d}-{end:%Y%m%d}", "limit": 1000})


def _by_day(espn_season: int, start: date, end: date) -> list:
    """One request per day (the way the NBA/NCAAM ingesters ask). The slowest, so the last resort."""
    events = []
    current = start
    while current <= end:
        try:
            events += _get({"seasontype": 3, "season": espn_season, "dates": f"{current:%Y%m%d}", "limit": 50})
        except Exception as e:
            print(f"  NFL: skipping {current} — {e}")
        current += timedelta(days=1)
    return events


STRATEGIES = [("per-week", _by_week), ("date range", _by_range), ("day by day", _by_day)]


def _get_events(espn_season: int, start: date, end: date) -> list:
    """All postseason games for the season. Tries the cheapest way first and moves on if it errors or finds nothing."""
    global last_strategy
    for name, fn in STRATEGIES:
        try:
            events = [e for e in fn(espn_season, start, end) if _is_postseason(e, espn_season)]
        except Exception as e:
            print(f"  NFL: asking ESPN {name} failed ({e}); trying another way")
            continue
        if events:
            last_strategy = name
            return events
    last_strategy = None
    return []


def fetch_nfl_bracket(omni_season_year: int, today: date | None = None) -> dict:
    """
    omni_season_year=2026 -> the 2026 NFL season (ESPN season=2026). Its playoffs are played in
    January and February 2027. (To check the parser against real, finished results, call it with the
    previous year: 2025 -> the Jan-Feb 2026 playoffs.)

    Returns {team displayName: placement} for the top 8.
    """
    today = today or date.today()
    start = date(omni_season_year + 1, 1, 1)
    end   = date(omni_season_year + 1, 2, 28)

    if today < start:
        return {}                       # postseason hasn't started: nothing to ask ESPN for
    end = min(end, today + timedelta(days=1))

    placements = {}
    for event in _get_events(omni_season_year, start, end):
        comp = (event.get("competitions") or [{}])[0]

        if not comp.get("status", {}).get("type", {}).get("completed"):
            continue                    # game not finished

        week = (event.get("week") or {}).get("number")
        round_num = detect_round(comp.get("notes", []), week)
        if round_num is None:
            labels = [n.get("headline") for n in comp.get("notes", []) if isinstance(n, dict)]
            is_pro_bowl = week == 4 or any("pro bowl" in (l or "").lower() for l in labels)
            if (event.get("season") or {}).get("type") == 3 and not is_pro_bowl:
                print(f"  NFL: couldn't tell which round '{event.get('name')}' is "
                      f"(notes={labels}, week={week}); skipped")
            continue
        if round_num == 1:
            continue                    # wild card losers are outside the top 8

        competitors = comp.get("competitors", [])
        if len(competitors) != 2:
            continue
        winner = next((c for c in competitors if c.get("winner") is True), None)
        loser  = next((c for c in competitors if c.get("winner") is False), None)
        if not winner or not loser:
            continue

        loser_name  = loser["team"]["displayName"]
        winner_name = winner["team"]["displayName"]

        placements[loser_name] = LOSER_PLACEMENT[round_num]
        if round_num == 4:
            placements[winner_name] = 1

    return placements