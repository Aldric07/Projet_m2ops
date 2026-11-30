-- 002 : état de chaque source suivie par le collecteur (cf. docs/donnees.md).

CREATE TABLE sources (
    nom                TEXT        PRIMARY KEY,
    type               TEXT        NOT NULL CHECK (type IN ('PQR', 'PQN')),
    region             TEXT,
    url_flux           TEXT        NOT NULL,
    actif              BOOLEAN     NOT NULL DEFAULT TRUE,
    derniere_reussite  TIMESTAMPTZ,
    derniere_tentative TIMESTAMPTZ,
    echecs_consecutifs INTEGER     NOT NULL DEFAULT 0 CHECK (echecs_consecutifs >= 0),
    derniere_erreur    TEXT,
    en_sommeil_depuis  TIMESTAMPTZ,
    etag               TEXT,
    last_modified      TEXT
);
