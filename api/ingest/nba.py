# api/ingest/nba.py
import httpx
from datetime import date, timedelta

ROUND_KEYWORDS = {
    "first round":    1,
    "semifinals":     2,   # catches "East Semifinals" and "West Semifinals"
    "finals - game":  3,   # catches "East Finals" and "West Finals" but NOT "NBA Finals"
    "nba finals":     4,
}

LOSER_PLACEMENT = {
    2: 5,
    3: 3,
    4: 2,
}

def detect_round(notes: list) -> int | None:
    for note in notes:
        headline = note.get("headline", "").lower()
        if "nba finals" in headline:
            return 4
        if "semifinals" in headline:   # must come before "finals" check
            return 2
        if "finals" in headline:       # east/west finals only
            return 3
        if "first round" in headline:
            return 1
    return None


def fetch_nba_bracket(omni_season_year: int) -> dict:
    """
    omni_season_year=2026 → ESPN season=2024 (2024-25 season, playoffs in 2025)
    omni_season_year=2027 → ESPN season=2025 (2025-26 season, playoffs in 2026)
    """
    espn_season  = omni_season_year - 2
    playoff_year = omni_season_year - 1  # calendar year playoffs are played

    start_date = date(playoff_year, 4, 12)
    end_date   = date(playoff_year, 6, 25)

    series_results = {}  # frozenset of team IDs → result dict

    current = start_date
    while current <= end_date:
        try:
            r = httpx.get(
                "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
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
            print(f"  NBA: skipping {current} — {e}")
            current += timedelta(days=1)
            continue

        for event in events:
            comp       = event.get("competitions", [{}])[0]
            series     = comp.get("series")
            comp_notes = comp.get("notes", [])

            if not series or not comp_notes:
                continue

            round_num = detect_round(comp_notes)
            if round_num is None or round_num == 1:
                continue

            series_competitors = series.get("competitors", [])
            if len(series_competitors) != 2:
                continue

            team_ids = frozenset(c["id"] for c in series_competitors)
            if team_ids in series_results:
                continue  # already processed

            # check if series is decided
            winner_entry = next((c for c in series_competitors if c.get("wins") == 4), None)
            if not winner_entry:
                continue

            loser_entry = next(c for c in series_competitors if c["id"] != winner_entry["id"])

            # get names from comp competitors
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