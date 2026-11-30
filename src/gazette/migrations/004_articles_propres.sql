-- 004 : sortie du nettoyage (TD 4). Chaque item brut traité va dans UNE des deux tables :
-- `articles_propres` s'il est gardé, `rejets` sinon (avec la règle qui l'a écarté).
-- L'id est celui de l'item brut : d'un article propre ou d'un rejet, on retrouve le fichier
-- articles_bruts/<source>/<id>.json et la source (traçabilité, cf. docs/donnees.md).

CREATE TABLE articles_propres (
    id           TEXT        PRIMARY KEY,
    source       TEXT        NOT NULL REFERENCES sources (nom) ON UPDATE CASCADE,
    lien         TEXT        NOT NULL,
    titre        TEXT        NOT NULL CHECK (titre <> ''),
    resume       TEXT        NOT NULL DEFAULT '' CHECK (char_length(resume) <= 300),
    publie_le    TIMESTAMPTZ NOT NULL,
    recupere_le  TIMESTAMPTZ NOT NULL,
    rubrique     TEXT,
    titre_normalise TEXT     NOT NULL,
    fichier_brut TEXT        NOT NULL,
    traite_le    TIMESTAMPTZ NOT NULL
);
CREATE INDEX articles_propres_publie_le_idx ON articles_propres (publie_le DESC);
CREATE INDEX articles_propres_traite_le_idx ON articles_propres (traite_le);

CREATE TABLE rejets (
    id           TEXT        PRIMARY KEY,
    source       TEXT        NOT NULL,
    lien         TEXT,
    titre        TEXT,
    publie_le    TIMESTAMPTZ,
    regle        TEXT        NOT NULL,
    detail       TEXT,
    fichier_brut TEXT        NOT NULL,
    traite_le    TIMESTAMPTZ NOT NULL
);
CREATE INDEX rejets_regle_idx ON rejets (regle);
CREATE INDEX rejets_traite_le_idx ON rejets (traite_le);
