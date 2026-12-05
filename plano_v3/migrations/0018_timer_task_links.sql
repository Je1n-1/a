-- Mantém os campos singulares existentes como snapshot retrocompatível.
CREATE TABLE timer_task_links (
    timer_id INTEGER NOT NULL REFERENCES timers(id) ON DELETE CASCADE,
    objective_id INTEGER NOT NULL REFERENCES objectives(id),
    stage_key TEXT NOT NULL,
    task_key TEXT NOT NULL,
    task_title TEXT NOT NULL,
    PRIMARY KEY (timer_id, task_key)
);
CREATE TABLE session_task_links (
    session_id INTEGER NOT NULL REFERENCES study_sessions(id) ON DELETE CASCADE,
    objective_id INTEGER NOT NULL REFERENCES objectives(id),
    stage_key TEXT NOT NULL,
    task_key TEXT NOT NULL,
    task_title TEXT NOT NULL,
    PRIMARY KEY (session_id, task_key)
);
CREATE INDEX timer_task_links_timer ON timer_task_links(timer_id);
CREATE INDEX session_task_links_session ON session_task_links(session_id);
