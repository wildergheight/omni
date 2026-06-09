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

def fetch_nhl_bracket(omni_season_year: int) -> dict:
    nhl_season = f"{omni_season_year - 1}{omni_season_year}"
    url = f"https://api-web.nhle.com/v1/playoff-series/carousel/{nhl_season}/"

    r = httpx.get(url, timeout=10)
    r.raise_for_status()
    data = r.json()

    placements = {}

    for round_data in data.get("rounds", []):
        round_num = round_data.get("roundNumber")

        for series in round_data.get("series", []):
            winner_id = series.get("winningTeamId")
            loser_id  = series.get("losingTeamId")

            if not winner_id or not loser_id:
                continue  # series not finished yet

            # find abbrev for winner and loser from topSeed/bottomSeed
            top    = series.get("topSeed", {})
            bottom = series.get("bottomSeed", {})

            id_to_abbrev = {
                top.get("id"):    top.get("abbrev"),
                bottom.get("id"): bottom.get("abbrev"),
            }

            winner_abbrev = id_to_abbrev.get(winner_id)
            loser_abbrev  = id_to_abbrev.get(loser_id)
            winner_name   = ABBREV_TO_NAME.get(winner_abbrev, winner_abbrev)
            loser_name    = ABBREV_TO_NAME.get(loser_abbrev,  loser_abbrev)

            if round_num == 4:       # Stanley Cup Final
                placements[winner_name] = 1
                placements[loser_name]  = 2
            elif round_num == 3:     # Conference Finals — both losers get 3rd
                placements[loser_name]  = 3
            elif round_num == 2:     # Second Round — losers get 5th-8th
                placements[loser_name]  = 5
            # Round 1 omitted — losers are 9th-16th

    return placements