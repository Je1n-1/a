CREATE TABLE objective_content_links (
    id           INTEGER PRIMARY KEY,
    objective_id INTEGER NOT NULL REFERENCES objectives(id) ON DELETE CASCADE,
    kind         TEXT    NOT NULL CHECK(kind IN ('subject','topic')),
    subject_id   INTEGER REFERENCES subjects(id),
    topic_id     INTEGER REFERENCES topics(id),
    position     INTEGER NOT NULL DEFAULT 0,
    CHECK(
        (kind='subject' AND subject_id IS NOT NULL AND topic_id IS NULL) OR
        (kind='topic'   AND topic_id  IS NOT NULL AND subject_id IS NULL)
    )
);
CREATE UNIQUE INDEX ocl_unique_subject ON objective_content_links(objective_id, subject_id)
    WHERE subject_id IS NOT NULL;
CREATE UNIQUE INDEX ocl_unique_topic ON objective_content_links(objective_id, topic_id)
    WHERE topic_id IS NOT NULL;
CREATE INDEX ocl_objective ON objective_content_links(objective_id, position);
