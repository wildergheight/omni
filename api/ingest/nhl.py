# api/ingest/nhl.py
import httpx

# Maps NHL team abbreviation to full name — must match your teams CSV exactly
ABBREV_TO_NAME = {
    "ANA": "Anaheim Ducks",
    "BOS": "Boston Bruins",
    "BUF": "Buffalo Sabres",
    "CAR": "Carolina Hurricanes",
    "CBJ": "Columbus Blue Jackets",
    "CGY": "Calgary Flames",
    "CHI": "Chicago Blackhawks",
    "COL": "Colorado Avalanche",
    "DAL": "Dallas Stars",
    "DET": "Detroit Red Wings",
    "EDM": "Edmonton Oilers",
    "FLA": "Florida Panthers",
    "LAK": "Los Angeles Kings",
    "MIN": "Minnesota Wild",
    "MTL": "Montreal Canadiens",
    "NJD": "New Jersey Devils",
    "NSH": "Nashville Predators",
    "NYI": "New York Islanders",
    "NYR": "New York Rangers",
    "OTT": "Ottawa Senators",
    "PHI": "Philadelphia Flyers",
    "PIT": "Pittsburgh Penguins",
    "SEA": "Seattle Kraken",
    "SJS": "San Jose Sharks",
    "STL": "St. Louis Blues",
    "TBL": "Tampa Bay Lightning",
    "TOR": "Toronto Maple Leafs",
    "UTA": "Utah Mammoth",
    "VAN": "Vancouver Canucks",
    "VGK": "Vegas Golden Knights",
    "WPG": "Winnipeg Jets",
    "WSH": "Washington Capitals",
}

def fetch_nhl_series(omni_season_year: int) -> list[dict]:
    """
    Every series in the season's playoff bracket (finished or not) as {"round": n, "series": {...}}.
    omni_season_year=2027 -> the 2026-27 season (the playoffs are played in spring 2027).
    The NHL only publishes the bracket once the playoffs start; until then it answers 404, which means
    "no bracket yet" (an empty list), not an error.
    """
    nhl_season = f"{omni_season_year - 1}{omni_season_year}"
    url = f"https://api-web.nhle.com/v1/playoff-series/carousel/{nhl_season}/"

    r = httpx.get(url, timeout=10)
    if r.status_code == 404:
        return []
    r.raise_for_status()

    out = []
    for round_data in r.json().get("rounds", []):
        for series in round_data.get("series", []):
            out.append({"round": round_data.get("roundNumber"), "series": series})
    return out


def series_result(series: dict) -> tuple[str, str] | None:
    """(winner abbrev, loser abbrev) of a finished series, or None while it's still being played."""
    winner_id = series.get("winningTeamId")
    loser_id  = series.get("losingTeamId")
    if not winner_id or not loser_id:
        return None                      # series not finished yet

    top    = series.get("topSeed", {})
    bottom = series.get("bottomSeed", {})
    id_to_abbrev = {
        top.get("id"):    top.get("abbrev"),
        bottom.get("id"): bottom.get("abbrev"),
    }
    return id_to_abbrev.get(winner_id), id_to_abbrev.get(loser_id)


def fetch_nhl_bracket(omni_season_year: int) -> dict:
    placements = {}

    for item in fetch_nhl_series(omni_season_year):
        result = series_result(item["series"])
        if not result:
            continue
        winner_abbrev, loser_abbrev = result
        if not winner_abbrev or not loser_abbrev:
            continue                     # can't tell which teams these were: skip rather than record a blank name
        winner_name = ABBREV_TO_NAME.get(winner_abbrev, winner_abbrev)
        loser_name  = ABBREV_TO_NAME.get(loser_abbrev,  loser_abbrev)

        round_num = item["round"]
        if round_num == 4:       # Stanley Cup Final
            placements[winner_name] = 1
            placements[loser_name]  = 2
        elif round_num == 3:     # Conference Finals — both losers get 3rd
            placements[loser_name]  = 3
        elif round_num == 2:     # Second Round — losers get 5th-8th
            placements[loser_name]  = 5
        # Round 1 omitted — losers are 9th-16th

    return placements