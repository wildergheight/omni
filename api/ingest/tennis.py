# api/ingest/tennis.py
import httpx

# ESPN WTA event IDs per slam per Omni season year
# Omni tennis season_year=2026: AO Jan 2026, FO May/Jun 2026, Wimbledon Jul 2026, USO Aug/Sep 2026
SLAM_EVENT_IDS = {
    2026: {
        "Australian Open":  "154-2026",
        "French Open":      "172-2026",
        "Wimbledon":        "188-2026",
        "US Open":          "189-2026",
    }
}

# roundType values for women's singles
SCORING_ROUNDS = {
    4: 1,   # R4 → 1 tennis point
    5: 2,   # QF → 2 tennis points
    6: 3,   # SF → 3 tennis points
    7: 5,   # finalist → 5 tennis points
    8: 8,   # winner → 8 tennis points (set on winner of final)
}

BASE_URL = "https://sports.core.api.espn.com/v2/sports/tennis/leagues/wta/events"


def fetch_slam_results(event_id: str) -> dict:
    """
    Returns {player_name: tennis_points} for one slam.
    Only fetches R4 and later (roundType >= 4, womens-singles only).
    Winner of final gets roundType=8 points, finalist gets 7.
    """
    player_points = {}

    # Fetch all competition pages — we filter by round so extra calls are minimal
    for page in [1, 2, 3, 4]:
        r = httpx.get(
            f"{BASE_URL}/{event_id}/competitions",
            params={"limit": 100, "page": page},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        data = r.json()
        items = data.get("items", [])
        if not items:
            break

        for item in items:
            comp_id = item.get("id")
            r2 = httpx.get(
                f"{BASE_URL}/{event_id}/competitions/{comp_id}",
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=10,
            )
            comp = r2.json()

            # Only women's singles
            if comp.get("type", {}).get("slug") != "womens-singles":
                continue

            round_type  = comp.get("round", {}).get("roundType", 0)
            if round_type < 4:
                continue  # skip early rounds

            competitors = comp.get("competitors", [])
            if len(competitors) != 2:
                continue

            # Check if completed via status ref
            status = comp.get("status", {})
            if isinstance(status, dict) and "$ref" in status:
                # fetch status
                sr = httpx.get(status["$ref"], headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
                completed = sr.json().get("type", {}).get("completed", False)
            else:
                completed = status.get("type", {}).get("completed", False)

            if not completed:
                continue

            winner = next((c for c in competitors if c.get("winner") is True), None)
            loser  = next((c for c in competitors if c.get("winner") is False), None)
            if not winner or not loser:
                continue

            winner_name = winner.get("name", "")
            loser_name  = loser.get("name", "")

            # Assign points — final winner gets 8, finalist gets 5
            if round_type == 7:  # final
                player_points[winner_name] = SCORING_ROUNDS[8]
                player_points[loser_name]  = SCORING_ROUNDS[7]
            else:
                loser_pts = SCORING_ROUNDS.get(round_type, 0)
                if loser_pts:
                    player_points[loser_name] = max(
                        player_points.get(loser_name, 0), loser_pts
                    )
                # winner advances so don't assign yet
                winner_pts = SCORING_ROUNDS.get(round_type + 1, 0)
                if winner_pts and winner_name not in player_points:
                    player_points[winner_name] = winner_pts

    return player_points


def fetch_tennis_aggregate(omni_season_year: int) -> dict:
    """
    Aggregates tennis points across all 4 slams.
    Returns {player_name: omni_placement (1-8)}.
    """
    slams = SLAM_EVENT_IDS.get(omni_season_year, {})
    if not slams:
        print(f"  Tennis: no slam IDs configured for {omni_season_year}")
        return {}

    totals = {}

    for slam_name, event_id in slams.items():
        if not event_id:
            print(f"  Tennis: skipping {slam_name} — no event ID")
            continue

        print(f"  Fetching {slam_name}...")
        try:
            results = fetch_slam_results(event_id)
            if not results:
                print(f"  Tennis: {slam_name} — no results yet")
                continue
            for name, pts in results.items():
                totals[name] = totals.get(name, 0) + pts
                print(f"    {name}: +{pts} pts")
        except Exception as e:
            print(f"  Tennis: {slam_name} failed — {e}")

    if not totals:
        return {}

    ranked = sorted(totals.items(), key=lambda x: x[1], reverse=True)
    placements = {}
    for i, (player, pts) in enumerate(ranked[:8], start=1):
        placements[player] = i
        print(f"  Final: #{i} {player} ({pts} pts)")

    return placements