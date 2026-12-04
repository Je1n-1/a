-- Direct objective-to-project links. Existing project and objective records stay unchanged.
CREATE TABLE objective_projects (
    objective_id INTEGER NOT NULL REFERENCES objectives(id) ON DELETE CASCADE,
    project_id   INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (objective_id, project_id)
);
CREATE INDEX objective_projects_obj ON objective_projects(objective_id, position);
CREATE INDEX objective_projects_prj ON objective_projects(project_id);
