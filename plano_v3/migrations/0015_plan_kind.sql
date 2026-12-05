-- Add a common type/deadline to plan items while retaining legacy project rows.
ALTER TABLE objectives ADD COLUMN plan_kind TEXT NOT NULL DEFAULT 'objective'
    CHECK(plan_kind IN ('objective','project'));
ALTER TABLE objectives ADD COLUMN deadline TEXT;
ALTER TABLE objectives ADD COLUMN project_ref INTEGER REFERENCES projects(id);
CREATE INDEX objectives_plan_kind ON objectives(plan_kind, archived_at);
CREATE UNIQUE INDEX objectives_project_ref ON objectives(project_ref)
    WHERE project_ref IS NOT NULL;
