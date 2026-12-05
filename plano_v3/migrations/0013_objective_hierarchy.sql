-- Two-level objective hierarchy: main objective -> subobjective.
ALTER TABLE objectives ADD COLUMN parent_id INTEGER REFERENCES objectives(id);
CREATE INDEX objective_parent ON objectives(parent_id);
