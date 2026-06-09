# api/ingest/ncaam.py
import httpx
from datetime import date, timedelta

def detect_round(notes: list) -> int | None:
    for note in notes:
        text = note.get("headline", "").lower() if isinstance(note, dict) else note.lower()
        if "national championship" in text:
            return 4
        if "final four" in text:
            return 3
        if "elite 8" in text:
            return 2
        # earlier rounds omitted — losers outside top 8
    return None

LOSER_PLACEMENT = {2: 5, 3: 3, 4: 2}


def fetch_ncaam_bracket(omni_season_year: int) -> dict:
    """
    omni_season_year=2027 → ESPN season=2027, tournament March-April 2027
    """
    start_date = date(omni_season_year, 3, 15)
    end_date   = date(omni_season_year, 4, 10)

    placements = {}

    current = start_date
    while current <= end_date:
        try:
            r = httpx.get(
                "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard",
                params={
                    "seasontype": 3,
                    "season":     omni_season_year,
                    "dates":      current.strftime("%Y%m%d"),
                    "limit":      50,
                },
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=10,
            )
            events = r.json().get("events", [])
        except Exception as e:
            print(f"  NCAAM: skipping {current} — {e}")
            current += timedelta(days=1)
            continue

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

        current += timedelta(days=1)

    return placements