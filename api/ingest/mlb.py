# api/ingest/mlb.py
import httpx
from datetime import date, timedelta

def detect_round(notes: list) -> int | None:
    for note in notes:
        text = note.lower() if isinstance(note, str) else note.get("headline", "").lower()
        if "world series" in text:
            return 4
        if "cs" in text or "championship" in text:   # ALCS, NLCS
            return 3
        if "ds" in text or "division" in text:        # ALDS, NLDS
            return 2
        # wild card omitted — 3-game series, losers outside top 8
    return None

WINS_NEEDED = {2: 3, 3: 4, 4: 4}  # round → wins to clinch series
LOSER_PLACEMENT = {2: 5, 3: 3, 4: 2}


def fetch_mlb_bracket(omni_season_year: int) -> dict:
    """
    omni_season_year=2026 → ESPN season=2026, playoffs October 2026
    """
    espn_season  = omni_season_year
    playoff_year = omni_season_year

    start_date = date(playoff_year, 10, 1)
    end_date   = date(playoff_year, 11, 5)

    series_results = {}

    current = start_date
    while current <= end_date:
        try:
            r = httpx.get(
                "https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/scoreboard",
                params={
                    "seasontype": 3,
                    "season":     espn_season,
                    "dates":      current.strftime("%Y%m%d"),
                    "limit":      50,
                },
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=10,
            )
            events = r.json().get("events", [])
        except Exception as e:
            print(f"  MLB: skipping {current} — {e}")
            current += timedelta(days=1)
            continue

        for event in events:
            comp       = event.get("competitions", [{}])[0]
            series     = comp.get("series")
            comp_notes = comp.get("notes", [])

            if not series or not comp_notes:
                continue

            round_num = detect_round(comp_notes)
            if round_num is None:
                continue

            series_competitors = series.get("competitors", [])
            if len(series_competitors) != 2:
                continue

            team_ids = frozenset(c["id"] for c in series_competitors)
            if team_ids in series_results:
                continue

            wins_needed  = WINS_NEEDED[round_num]
            winner_entry = next((c for c in series_competitors if c.get("wins") == wins_needed), None)
            if not winner_entry:
                continue

            loser_entry = next(c for c in series_competitors if c["id"] != winner_entry["id"])

            comp_teams = {
                c["team"]["id"]: c["team"]["displayName"]
                for c in comp.get("competitors", [])
            }

            winner_name = comp_teams.get(winner_entry["id"], winner_entry["id"])
            loser_name  = comp_teams.get(loser_entry["id"],  loser_entry["id"])

            series_results[team_ids] = {
                "round_num":   round_num,
                "winner_name": winner_name,
                "loser_name":  loser_name,
            }

        current += timedelta(days=1)

    placements = {}
    for series in series_results.values():
        round_num   = series["round_num"]
        winner_name = series["winner_name"]
        loser_name  = series["loser_name"]

        if round_num == 4:
            placements[winner_name] = 1
            placements[loser_name]  = LOSER_PLACEMENT[4]
        elif round_num in LOSER_PLACEMENT:
            placements[loser_name]  = LOSER_PLACEMENT[round_num]

    return placements