# api/ingest/f1.py
import httpx

def fetch_f1_standings(omni_season_year: int) -> dict:
    """
    Returns {driver_name: placement (1-8)} from current F1 standings.
    Uses Jolpica API (Ergast mirror).
    Driver names must match your teams CSV exactly.
    """
    url = f"https://api.jolpi.ca/ergast/f1/{omni_season_year}/driverstandings.json"

    r = httpx.get(url, timeout=10)
    r.raise_for_status()
    data = r.json()

    try:
        standings = (
            data["MRData"]["StandingsTable"]["StandingsLists"][0]["DriverStandings"]
        )
    except (KeyError, IndexError):
        print(f"  F1: no standings data for {omni_season_year}")
        return {}

    placements = {}
    for entry in standings:
        pos = int(entry["position"])
        if pos > 8:
            break
        driver = entry["Driver"]
        name = f"{driver['givenName']} {driver['familyName']}"
        placements[name] = pos
        print(f"  F1: #{pos} {name}")

    return placements