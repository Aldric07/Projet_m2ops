-- 005 : contrôles de qualité et métriques (TD 4), écrits après chaque passage.
-- `controles` : le résultat de chaque fait vérifié (vrai ou faux), pour l'historique et pour
--               n'alerter qu'au moment où un fait devient faux.
-- `metriques` : les chiffres de chaque passage (entrés, gardés, rejetés, par règle, par
--               source…), à lire par l'outil de supervision du TD 8.

CREATE TABLE controles (
    id        BIGSERIAL   PRIMARY KEY,
    verifie_le TIMESTAMPTZ NOT NULL,
    fait      TEXT        NOT NULL,
    ok        BOOLEAN     NOT NULL,
    valeur    DOUBLE PRECISION,
    seuil     DOUBLE PRECISION,
    message   TEXT        NOT NULL
);
CREATE INDEX controles_fait_verifie_le_idx ON controles (fait, verifie_le DESC);

CREATE TABLE metriques (
    id          BIGSERIAL   PRIMARY KEY,
    mesure_le   TIMESTAMPTZ NOT NULL,
    nom         TEXT        NOT NULL,
    valeur      DOUBLE PRECISION NOT NULL,
    etiquettes  JSONB       NOT NULL DEFAULT '{}'
);
CREATE INDEX metriques_nom_mesure_le_idx ON metriques (nom, mesure_le DESC);
