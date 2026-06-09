# api/ingest/cfb.py
import httpx

def detect_round(notes: list) -> int | None:
    for note in notes:
        text = note.get("headline", note) if isinstance(note, dict) else note
        text = text.lower()
        # Must contain "college football playoff" to exclude FCS games
        if "college football playoff" not in text:
            return None
        if "national championship" in text:
            return 4
        if "semifinal" in text:
            return 3
        if "quarterfinal" in text:
            return 2
        # first round omitted
    return None

LOSER_PLACEMENT = {2: 5, 3: 3, 4: 2}


def fetch_cfb_bracket(omni_season_year: int) -> dict:
    """
    omni_season_year=2026 → ESPN season=2025, playoff games in Jan 2026
    Uses a date anchor during bowl season to force ESPN to return all postseason events.
    """
    espn_season  = omni_season_year - 1
    date_anchor  = f"{omni_season_year}0101"  # Jan 1 of playoff year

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
    events = r.json().get("events", [])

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