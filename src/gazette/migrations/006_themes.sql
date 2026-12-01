-- 006 : regroupement par thèmes (TD 5).
-- `embeddings`      : cache des vecteurs, un par article et par version de modèle ;
-- `runs`            : chaque exécution du regroupement, avec ses données, paramètres,
--                     métriques et artefacts (et l'identifiant du run MLflow correspondant) ;
-- `themes`          : les thèmes produits par un run ;
-- `articles_themes` : à quel thème chaque article a été rattaché, dans quel run.
-- Les thèmes « du jour » sont ceux du dernier run réussi (vue `themes_du_jour`).
--
-- La migration 001 avait créé, d'après la note de cadrage, des tables `themes` et
-- `article_theme` jamais remplies (vides, vérifié le 30/11/2026). Une migration mergée ne se
-- modifie pas : c'est ici qu'on les remplace par le modèle du TD 5, rattaché aux runs.
DROP TABLE IF EXISTS article_theme;
DROP TABLE IF EXISTS themes;

CREATE TABLE embeddings (
    article_id TEXT        NOT NULL REFERENCES articles_propres (id) ON DELETE CASCADE,
    modele     TEXT        NOT NULL,
    revision   TEXT        NOT NULL,
    vecteur    REAL[]      NOT NULL,
    calcule_le TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (article_id, modele, revision)
);

CREATE TABLE runs (
    run_id          TEXT        PRIMARY KEY,
    mlflow_run_id   TEXT,
    debut           TIMESTAMPTZ NOT NULL,
    fin             TIMESTAMPTZ,
    statut          TEXT        NOT NULL CHECK (statut IN ('en_cours', 'reussi', 'echoue')),
    fenetre_debut   TIMESTAMPTZ NOT NULL,
    fenetre_fin     TIMESTAMPTZ NOT NULL,
    nb_articles     INTEGER     NOT NULL DEFAULT 0,
    hash_entree     TEXT,
    modele          TEXT        NOT NULL,
    revision        TEXT        NOT NULL,
    parametres      JSONB       NOT NULL,
    metriques       JSONB       NOT NULL DEFAULT '{}',
    artefacts       JSONB       NOT NULL DEFAULT '{}',
    erreur          TEXT
);
CREATE INDEX runs_debut_idx ON runs (debut DESC);

CREATE TABLE themes (
    id        BIGSERIAL PRIMARY KEY,
    run_id    TEXT      NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    numero    INTEGER   NOT NULL,
    nom       TEXT      NOT NULL,
    mots_cles TEXT[]    NOT NULL,
    taille    INTEGER   NOT NULL CHECK (taille > 0),
    UNIQUE (run_id, numero)
);

CREATE TABLE articles_themes (
    run_id     TEXT   NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    article_id TEXT   NOT NULL REFERENCES articles_propres (id) ON DELETE CASCADE,
    theme_id   BIGINT REFERENCES themes (id) ON DELETE CASCADE,  -- NULL : bruit (aucun thème)
    probabilite REAL,
    PRIMARY KEY (run_id, article_id)
);
CREATE INDEX articles_themes_theme_idx ON articles_themes (theme_id);

CREATE VIEW themes_du_jour AS
SELECT t.*
FROM themes t
WHERE t.run_id = (SELECT run_id FROM runs WHERE statut = 'reussi' ORDER BY debut DESC LIMIT 1);
