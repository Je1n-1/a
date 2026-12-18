-- Registra todos os tópicos selecionados no relógio antes de finalizar a sessão.
CREATE TABLE timer_topic_links (
    timer_id INTEGER NOT NULL REFERENCES timers(id) ON DELETE CASCADE,
    topic_id INTEGER NOT NULL REFERENCES topics(id),
    topic_name TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (timer_id, topic_id)
);
CREATE INDEX timer_topic_links_timer ON timer_topic_links(timer_id);
