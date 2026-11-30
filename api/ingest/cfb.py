# api/ingest/cfb.py
import httpx

def detect_round(notes: list) -> int | None:
    for note in notes:
        text = note.get("headline", note) if isinstance(note, dict) else note
        text = text.lower()
        # Must contain "college football playoff" to exclude FCS games
        if "college football playoff" not in text:
            continue                  # not this label: check the game's other labels before giving up
        if "national championship" in text:
            return 4
        if "semifinal" in text:
            return 3
        if "quarterfinal" in text:
            return 2
        # first round omitted
    return None

LOSER_PLACEMENT = {2: 5, 3: 3, 4: 2}


def fetch_cfb_events(omni_season_year: int) -> list:
    """
    omni_season_year=2026 -> the 2026 season (ESPN season=2026). Its playoff runs December 2026 to
    January 2027, so the date anchor is Jan 1 of the NEXT year. (This matches sports.csv and the schedule,
    where CFB "2026" means the season that starts in fall 2026. To check the parser against real, finished
    results, use the previous year: 2025 -> the Dec 2025 / Jan 2026 playoff.)
    Uses a date anchor during bowl season to force ESPN to return all postseason events.
    """
    espn_season = omni_season_year
    date_anchor = f"{omni_season_year + 1}0101"  # Jan 1 of the year the playoff ends

    r = httpx.get(
        "https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard",
        params={
            "seasontype": 3,
            "season":     espn_season,
            "dates":      date_anchor,
            "limit":      100,
        },
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=10,
    )
    r.raise_for_status()
    return r.json().get("events", [])


def fetch_cfb_bracket(omni_season_year: int) -> dict:
    events = fetch_cfb_events(omni_season_year)

    placements = {}

    for event in events:
        comp = event.get("competitions", [{}])[0]

        if not comp.get("status", {}).get("type", {}).get("completed"):
            continue

        notes     = comp.get("notes", [])
        round_num = detect_round(notes)
        if round_num is None:
            continue

        competitors = comp.get("competitors", [])
        if len(competitors) != 2:
            continue

        winner = next((c for c in competitors if c.get("winner") is True), None)
        loser  = next((c for c in competitors if c.get("winner") is False), None)
        if not winner or not loser:
            continue

        winner_name = winner["team"]["displayName"]
        loser_name  = loser["team"]["displayName"]

        placements[loser_name] = LOSER_PLACEMENT[round_num]
        if round_num == 4:
            placements[winner_name] = 1

    return placements