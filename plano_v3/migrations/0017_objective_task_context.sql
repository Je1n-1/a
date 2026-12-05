-- Keep stage/task names as historical labels; objective paths can be revised.
ALTER TABLE study_sessions ADD COLUMN objective_stage_key TEXT;
ALTER TABLE study_sessions ADD COLUMN objective_stage_title TEXT;
ALTER TABLE study_sessions ADD COLUMN objective_task_key TEXT;
ALTER TABLE study_sessions ADD COLUMN objective_task_title TEXT;
ALTER TABLE timers ADD COLUMN objective_stage_key TEXT;
ALTER TABLE timers ADD COLUMN objective_stage_title TEXT;
ALTER TABLE timers ADD COLUMN objective_task_key TEXT;
ALTER TABLE timers ADD COLUMN objective_task_title TEXT;
CREATE INDEX sessions_objective_task ON study_sessions(objective_id,objective_task_key)
    WHERE objective_id IS NOT NULL AND objective_task_key IS NOT NULL;
