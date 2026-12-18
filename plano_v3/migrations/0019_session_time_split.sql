-- Fatias de tempo da sessão, mantendo o total original em study_sessions/session_days.
ALTER TABLE session_task_links ADD COLUMN allocated_seconds INTEGER
    CHECK(allocated_seconds IS NULL OR allocated_seconds >= 0);

ALTER TABLE study_sessions ADD COLUMN time_split_version INTEGER NOT NULL DEFAULT 1;

CREATE TABLE session_topic_links (
    session_id INTEGER NOT NULL REFERENCES study_sessions(id) ON DELETE CASCADE,
    topic_id INTEGER NOT NULL REFERENCES topics(id),
    topic_name TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    allocated_seconds INTEGER CHECK(allocated_seconds IS NULL OR allocated_seconds >= 0),
    PRIMARY KEY (session_id, topic_id)
);
CREATE INDEX session_topic_links_session ON session_topic_links(session_id);
CREATE INDEX session_topic_links_topic ON session_topic_links(topic_id);
