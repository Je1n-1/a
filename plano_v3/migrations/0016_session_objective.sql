-- Add an optional objective label to active and completed study records.
ALTER TABLE study_sessions ADD COLUMN objective_id INTEGER REFERENCES objectives(id);
ALTER TABLE study_sessions ADD COLUMN objective_title TEXT;
ALTER TABLE timers ADD COLUMN objective_id INTEGER REFERENCES objectives(id);
ALTER TABLE timers ADD COLUMN objective_title TEXT;
CREATE INDEX sessions_objective ON study_sessions(objective_id)
    WHERE objective_id IS NOT NULL;
