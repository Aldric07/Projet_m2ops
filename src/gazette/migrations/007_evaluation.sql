-- 007 : évaluation, registre de versions, relectures (TD 6).
-- `runs.verdict`     : accepte / revue / recale, avec ses raisons ; un run recalé ne publie rien ;
-- `runs.version`     : la version du registre utilisée par le run ;
-- `versions_modele`  : le registre (une seule version en `production` à la fois) ;
-- `promotions`       : chaque changement de version en service (qui, quand, pourquoi) ;
-- `relectures`       : l'échantillon d'articles relu à la main, article par article.

ALTER TABLE runs
    ADD COLUMN version TEXT,
    ADD COLUMN verdict TEXT CHECK (verdict IN ('accepte', 'revue', 'recale')),
    ADD COLUMN raisons JSONB NOT NULL DEFAULT '[]',
    ADD COLUMN evalue_le TIMESTAMPTZ;

-- Les runs réussis d'avant le TD 6 ont publié leurs thèmes sans évaluation automatique : on le
-- dit tel quel, pour que la vue des thèmes du jour continue de les montrer.
UPDATE runs SET verdict = 'accepte',
                raisons = '["antérieur au TD 6 : publié sans évaluation automatique"]'
WHERE statut = 'reussi';

CREATE TABLE versions_modele (
    version    TEXT        PRIMARY KEY,               -- v1, v2…
    numero     INTEGER     NOT NULL UNIQUE,
    empreinte  TEXT        NOT NULL UNIQUE,           -- SHA-256 des paramètres
    parametres JSONB       NOT NULL,                  -- tout config/clustering.yaml
    statut     TEXT        NOT NULL
               CHECK (statut IN ('candidat', 'production', 'archivee', 'recalee')),
    run_id     TEXT        REFERENCES runs (run_id) ON DELETE SET NULL,  -- run qui l'a évaluée
    commit_git TEXT,
    creee_le   TIMESTAMPTZ NOT NULL DEFAULT now(),
    promue_le  TIMESTAMPTZ,
    par_qui    TEXT
);
-- Jamais deux versions en service en même temps.
CREATE UNIQUE INDEX versions_modele_une_production ON versions_modele ((true))
    WHERE statut = 'production';

ALTER TABLE runs ADD FOREIGN KEY (version) REFERENCES versions_modele (version);

CREATE TABLE promotions (
    id         BIGSERIAL   PRIMARY KEY,
    le         TIMESTAMPTZ NOT NULL,
    action     TEXT        NOT NULL
               CHECK (action IN ('initialisation', 'promotion', 'retour_arriere', 'recalage')),
    version    TEXT        NOT NULL REFERENCES versions_modele (version),
    precedente TEXT        REFERENCES versions_modele (version),
    par_qui    TEXT        NOT NULL,
    motif      TEXT
);

CREATE TABLE relectures (
    run_id      TEXT        NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    article_id  TEXT        NOT NULL REFERENCES articles_propres (id) ON DELETE CASCADE,
    theme_id    BIGINT      REFERENCES themes (id) ON DELETE SET NULL,
    bien_place  BOOLEAN     NOT NULL,
    commentaire TEXT,
    par_qui     TEXT        NOT NULL,
    le          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, article_id)
);

-- Les thèmes du jour : ceux du dernier run réussi ET évalué sans être recalé.
CREATE OR REPLACE VIEW themes_du_jour AS
SELECT t.*
FROM themes t
WHERE t.run_id = (
    SELECT run_id FROM runs
    WHERE statut = 'reussi' AND verdict IN ('accepte', 'revue')
    ORDER BY debut DESC LIMIT 1
);

-- « Quelle version tourne ce matin, et avec quels paramètres ? » en une requête.
CREATE VIEW version_en_service AS
SELECT version, parametres, promue_le, par_qui, run_id, commit_git
FROM versions_modele WHERE statut = 'production';
