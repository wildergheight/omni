# api/ingest/espn_check.py
"""
Shows what a data source returns for a sport's postseason and how our parser reads it, then which team in
your database each name matches. Read-only: it fetches and prints, and never writes to the database.

    docker compose exec -T api python -m ingest.espn_check nfl 2025       # game-by-game table (ESPN)
    docker compose exec -T api python -m ingest.espn_check cfb 2025       # game-by-game table (ESPN)
    docker compose exec -T api python -m ingest.espn_check nhl 2026       # series-by-series table (the NHL's own feed)
    docker compose exec -T api python -m ingest.espn_check nba 2026       # placements + database matching
    (also: mlb, ncaam, f1, golf)
    docker compose exec -T api python -m ingest.espn_check probe 2025     # NFL: tries every way of asking ESPN

The year is the sport's season_year on your site. To check a parser against real, finished results, use
LAST season: one year before the sport's current season_year (NHL/NBA/NCAAM: 2026, since the site's current
season is 2027; MLB/golf/F1/CFB/NFL: 2025). A season that hasn't started shows nothing.

Send me the output if a game/series shows "?", a placement looks wrong, or a name says NO MATCH.
"""
import json
import sys
from datetime import date, timedelta

ROUND_NAMES = {1: "wild card", 2: "divisional/QF", 3: "semi/conf", 4: "final", None: "?"}


def _rows(events, detect):
    rows = []
    for e in events:
        comp = (e.get("competitions") or [{}])[0]
        notes = [n.get("headline") for n in comp.get("notes", []) if isinstance(n, dict)]
        week = (e.get("week") or {}).get("number")
        try:
            rnd = detect(comp.get("notes", []), week)
        except TypeError:
            rnd = detect(comp.get("notes", []))
        label = ROUND_NAMES.get(rnd, "?")
        if rnd is None and any("first round" in (n or "").lower() for n in notes):
            label = "1st rd (no pts)"          # college playoff first round: intentionally not scored
        rows.append((
            (e.get("date") or "")[:10],
            label,
            week if week is not None else "-",
            "done" if comp.get("status", {}).get("type", {}).get("completed") else "not final",
            e.get("name", "?"),
            notes,
        ))
    return sorted(rows)


def _trim(event):
    """A small, readable slice of one ESPN event (for the probe)."""
    comp = (event.get("competitions") or [{}])[0]
    return {
        "name": event.get("name"),
        "date": event.get("date"),
        "season": event.get("season"),
        "week": event.get("week"),
        "status_type": (comp.get("status") or {}).get("type", {}).get("name"),
        "completed": (comp.get("status") or {}).get("type", {}).get("completed"),
        "notes": comp.get("notes"),
        "competitors": [
            {"team": (c.get("team") or {}).get("displayName"), "winner": c.get("winner"), "score": c.get("score")}
            for c in comp.get("competitors", [])
        ],
    }


def probe(year):
    """Try each way of asking ESPN for the NFL postseason and report what comes back. Never raises."""
    from ingest import nfl
    start, end = date(year + 1, 1, 1), date(year + 1, 2, 28)
    print(f"Probing ESPN for the NFL {year} season's postseason ({start} to {end}).\n")
    for name, fn in nfl.STRATEGIES:
        print(f"== {name} ==")
        try:
            events = fn(year, start, min(end, date.today() + timedelta(days=1)))
        except Exception as e:
            print(f"   FAILED: {type(e).__name__}: {e}\n")
            continue
        post = [e for e in events if nfl._is_postseason(e, year)]
        print(f"   {len(events)} event(s) returned, {len(post)} are {year}-season postseason games")
        for e in post[:2]:
            print("   sample:", json.dumps(_trim(e), ensure_ascii=False))
        labels = sorted({n.get("headline") for e in post for n in ((e.get("competitions") or [{}])[0].get("notes") or []) if isinstance(n, dict)})
        print(f"   distinct labels: {labels}\n")


GENERIC = {"nba": "fetch_nba_bracket", "mlb": "fetch_mlb_bracket", "ncaam": "fetch_ncaam_bracket",
           "f1": "fetch_f1_standings", "golf": "fetch_golf_aggregate"}


def _check_nhl(year):
    from ingest import nhl
    print(f"NHL season {year}: the {year - 1}-{year} playoffs (the NHL's own bracket feed, not ESPN)...")
    items = nhl.fetch_nhl_series(year)
    if not items:
        print("The NHL has no playoff bracket for that season (a 404 means the playoffs haven't started yet). "
              "Try last season's year to check the parser.")
        return
    print(f"The NHL returned {len(items)} series.\n")
    print(f"{'rd':>2}  {'matchup':<13}  {'score':<5}  {'winner':<6}  status")
    unmapped = set()
    for item in items:
        series = item["series"]
        top, bottom = series.get("topSeed") or {}, series.get("bottomSeed") or {}
        ta, ba = top.get("abbrev", "?"), bottom.get("abbrev", "?")
        result = nhl.series_result(series)
        for ab in (ta, ba):
            if ab != "?" and ab not in nhl.ABBREV_TO_NAME:
                unmapped.add(ab)
        score = f"{top.get('wins', '?')}-{bottom.get('wins', '?')}"
        winner = (result[0] if result else "-") or "?"
        print(f"{item['round']!s:>2}  {ta + ' v ' + ba:<13}  {score:<5}  {winner:<6}  {'done' if result else 'not finished'}")

    placements = nhl.fetch_nhl_bracket(year)
    print(f"\nPlacements the ingest would write ({len(placements)}):")
    for team, place in sorted(placements.items(), key=lambda kv: (kv[1], kv[0])):
        print(f"  {place}: {team}")
    print("\nExpect (once every series is done): 1 Cup winner, 1 finalist, 2 conference-final losers (3rd), "
          "4 second-round losers (5th).")
    if unmapped:
        print(f"\nNOT in ABBREV_TO_NAME (ingest/nhl.py), so these would not match your teams: {sorted(unmapped)}")
    _print_db_matches("nhl", placements)


def _check_generic(sport, year):
    from ingest import runner
    fetch = getattr(runner, GENERIC[sport])
    print(f"{sport.upper()} season {year}: running the ingester's fetch (read-only). This can take a minute...")
    placements = fetch(year)
    if not placements:
        print("\nNothing came back (the season may not have started, or ended without results the parser reads).")
        return
    print(f"\nPlacements the ingest would write ({len(placements)}):")
    for team, place in sorted(placements.items(), key=lambda kv: (kv[1], kv[0])):
        print(f"  {place}: {team}")
    _print_db_matches(sport, placements)


def main():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "probe" and args[1].isdigit():
        return probe(int(args[1]))
    if len(args) != 2 or args[0] not in ("nfl", "cfb", "nhl") + tuple(GENERIC) or not args[1].isdigit():
        sys.exit(__doc__)
    sport, year = args[0], int(args[1])
    if sport == "nhl":
        return _check_nhl(year)
    if sport in GENERIC:
        return _check_generic(sport, year)

    if sport == "nfl":
        from ingest import nfl
        start, end = date(year + 1, 1, 1), date(year + 1, 2, 28)
        print(f"NFL season {year}: asking ESPN for postseason games {start} to {end}...")
        if date.today() < start:
            print("That postseason hasn't started yet, so the ingest asks ESPN for nothing. Try last season's year.")
            return
        events = nfl._get_events(year, start, min(end, date.today() + timedelta(days=1)))
        print(f"(asked ESPN: {nfl.last_strategy or 'every way failed or found nothing'})")
        detect, bracket = nfl.detect_round, nfl.fetch_nfl_bracket
    else:
        from ingest import cfb
        print(f"CFB season {year}: asking ESPN for the playoff (anchored on Jan 1, {year + 1})...")
        events = cfb.fetch_cfb_events(year)
        detect, bracket = cfb.detect_round, cfb.fetch_cfb_bracket

    print(f"ESPN returned {len(events)} game(s).\n")
    print(f"{'date':10}  {'round':15}  {'wk':>2}  {'status':9}  game  |  ESPN labels")
    for d, rnd, wk, status, name, notes in _rows(events, detect):
        print(f"{d:10}  {rnd:15}  {wk!s:>2}  {status:9}  {name}  |  {notes}")

    placements = bracket(year)
    print(f"\nPlacements the ingest would write ({len(placements)}):")
    for team, place in sorted(placements.items(), key=lambda kv: (kv[1], kv[0])):
        print(f"  {place}: {team}")
    print("\nExpect: 1 winner, 1 runner-up, 2 semi/conference losers (3rd), 4 divisional/quarterfinal losers (5th).")

    _print_db_matches(sport, placements)


def _print_db_matches(slug, placements):
    """Read-only: which team in your database each ESPN name would be matched to (default league)."""
    try:
        from database import SessionLocal
        from leagues import default_league
        import models
        from ingest.runner import find_team
        db = SessionLocal()
    except Exception as e:                      # no database available / old runner: skip this part
        print(f"\n(Skipped database matching: {e})")
        return
    try:
        league = default_league(db)
        sport = db.query(models.Sport).filter_by(league_id=league.id, slug=slug).first() if league else None
        if not sport:
            print(f"\n(No '{slug}' sport in the default league, so skipped database matching.)")
            return
        print(f"\nDatabase matching ('{league.name}' / {sport.name}). Nothing is written:")
        bad = 0
        for name in sorted(placements, key=lambda n: (placements[n], n)):
            team = find_team(name, sport.id, db)
            if team:
                print(f"  OK   {name}  ->  {team.name.strip()}")
            else:
                bad += 1
                print(f"  NO MATCH  {name}  <- add this team, or an alias in ingest/runner.py (ALIASES)")
        print("All names matched." if not bad else f"{bad} name(s) would NOT be scored until fixed.")
    finally:
        db.close()


if __name__ == "__main__":
    main()