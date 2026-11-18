-- db/migrate_draft.sql (safe to re-run)
BEGIN;

ALTER TABLE drafters ADD COLUMN IF NOT EXISTS phone VARCHAR;
ALTER TABLE drafters ADD COLUMN IF NOT EXISTS access_token VARCHAR;
UPDATE drafters
   SET access_token = substr(md5(random()::text || id::text), 1, 12)
 WHERE access_token IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_drafters_access_token ON drafters (access_token);

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_picks_league_team') THEN
    ALTER TABLE picks ADD CONSTRAINT uq_picks_league_team UNIQUE (league_id, team_id);
  END IF;
END $$;

COMMIT;