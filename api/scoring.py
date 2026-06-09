# api/scoring.py

PLACEMENT_POINTS = {
    1: 80,
    2: 50,
    3: 30,
    4: 30,
    5: 20,
    6: 20,
    7: 20,
    8: 20,
}

def points_for_placement(placement: int) -> float:
    return PLACEMENT_POINTS.get(placement, 0.0)