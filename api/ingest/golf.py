# api/ingest/golf.py
import httpx

MAJOR_EVENT_IDS = {
    2026: {
        "Masters":           {"id": "401811941", "date": "20260413"},
        "PGA Championship":  {"id": "401811947", "date": "20260517"},
        "US Open":           {"id": None,         "date": "20260621"},
        "Open Championship": {"id": "401811957",  "date": "20260719"},
    }
}

# Points per finishing position at each major (intermediate "golf points")
MAJOR_POINTS = {
    1: 8, 2: 5, 3: 3, 4: 3,
    5: 2, 6: 2, 7: 2, 8: 2,
    9: 1, 10: 1, 11: 1, 12: 1, 13: 1, 14: 1, 15: 1, 16: 1,
}


def fetch_major_results(event_id: str, date_str: str) -> list[dict]:
    """
    Returns list of {name, order} for top 16 finishers.
    Handles ties — multiple players can share the same order value.
    """
    r = httpx.get(
        "https://site.api.espn.com/apis/site/v2/sports/golf/pga/scoreboard",
        params={"dates": date_str},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=10,
    )
    r.raise_for_status()
    events = r.json().get("events", [])

    event = next((e for e in events if e.get("id") == event_id), None)
    if not event:
        return []

    comp        = event.get("competitions", [{}])[0]
    competitors = comp.get("competitors", [])

    results = []
    for c in competitors:
        pos  = c.get("order")
        name = c.get("athlete", {}).get("displayName", "")
        if pos and name and pos <= 16:
            results.append({"name": name, "order": pos})

    return results


def compute_major_points(results: list[dict]) -> dict:
    """
    Converts finishing positions to golf points with tie averaging.
    e.g. 3-way tie for 2nd: positions 2,3,4 → avg(5,3,3) = 3.67 each
    """
    if not results:
        return {}

    # Group players by finishing position
    from collections import defaultdict
    groups = defaultdict(list)
    for r in results:
        groups[r["order"]].append(r["name"])

    player_points = {}
    pos = 1
    while pos <= 16:
        players_at_pos = groups.get(pos, [])
        if not players_at_pos:
            pos += 1
            continue

        count = len(players_at_pos)
        # Average points across all tied positions
        tied_positions = range(pos, pos + count)
        available_pts  = [MAJOR_POINTS.get(p, 0) for p in tied_positions]
        avg_pts        = sum(available_pts) / count

        for name in players_at_pos:
            player_points[name] = round(avg_pts, 4)

        pos += count

    return player_points


def fetch_golf_aggregate(omni_season_year: int) -> dict:
    majors = MAJOR_EVENT_IDS.get(omni_season_year, {})
    if not majors:
        print(f"  Golf: no major IDs configured for {omni_season_year}")
        return {}

    totals = {}  # player_name → cumulative golf points

    for major_name, config in majors.items():
        event_id = config["id"]
        date_str = config["date"]

        if not event_id:
            print(f"  Golf: skipping {major_name} — no event ID yet")
            continue

        try:
            results = fetch_major_results(event_id, date_str)
            if not results:
                print(f"  Golf: {major_name} — no results found")
                continue

            points = compute_major_points(results)
            for name, pts in points.items():
                totals[name] = round(totals.get(name, 0) + pts, 4)
                print(f"  {major_name}: {name} → +{pts} pts")

        except Exception as e:
            print(f"  Golf: {major_name} failed — {e}")

    if not totals:
        return {}

    ranked = sorted(totals.items(), key=lambda x: x[1], reverse=True)
    placements = {}
    for i, (player, pts) in enumerate(ranked[:8], start=1):
        placements[player] = i
        print(f"  Final: #{i} {player} ({pts} pts)")

    return placements