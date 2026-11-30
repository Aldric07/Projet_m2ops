-- 003 : journal des passages du collecteur, une ligne par source et par passage.
-- Sert à répondre à « combien d'articles par source, et lesquelles ont dormi ? ».

CREATE TABLE collectes (
    id       BIGSERIAL   PRIMARY KEY,
    source   TEXT        NOT NULL REFERENCES sources (nom) ON UPDATE CASCADE ON DELETE CASCADE,
    debut    TIMESTAMPTZ NOT NULL,
    statut   TEXT        NOT NULL CHECK (statut IN ('ok', 'non_modifie', 'echec', 'sommeil')),
    http     INTEGER,
    recus    INTEGER     NOT NULL DEFAULT 0,
    ecrits   INTEGER     NOT NULL DEFAULT 0,
    ignores  INTEGER     NOT NULL DEFAULT 0,
    duree_ms INTEGER     NOT NULL DEFAULT 0,
    erreur   TEXT
);

CREATE INDEX collectes_source_debut_idx ON collectes (source, debut DESC);
