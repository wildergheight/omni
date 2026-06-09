import csv
from database import SessionLocal
from models import Sport, Team

db = SessionLocal()

# 1. seed sports
with open("seeds/sports.csv") as f:
    for row in csv.DictReader(f):
        exists = db.query(Sport).filter_by(slug=row["slug"]).first()
        if not exists:
            db.add(Sport(**row))

db.commit()

# 2. seed teams from each CSV
import glob

for filepath in glob.glob("seeds/teams_*.csv"):
    with open(filepath) as f:
        for row in csv.DictReader(f):
            sport = db.query(Sport).filter_by(slug=row["sport_slug"]).first()
            exists = db.query(Team).filter_by(name=row["name"], sport_id=sport.id).first()
            if not exists:
                db.add(Team(name=row["name"], sport_id=sport.id))

db.commit()
db.close()
print("Seeded.")