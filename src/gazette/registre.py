"""Registre des versions du modèle de regroupement (TD 6) : table `versions_modele`.

Une « version », c'est un jeu complet de paramètres (modèle d'embeddings et sa révision,
HDBSCAN, nommage : tout config/clustering.yaml), identifié par son empreinte SHA-256.
Statuts : `candidat` (en cours d'évaluation), `production` (celle qui tourne, une seule),
`archivee` (a tourné, remplacée), `recalee` (candidate qui n'a pas passé les seuils).

Le circuit :
- au démarrage, le pipeline lit les paramètres de la version en `production` (plus de
  paramètres codés en dur) ;
- si config/clustering.yaml (sur `main`) contient des paramètres **jamais vus**, une version
  `candidat` est créée et c'est elle que le run du jour évalue ; acceptée, elle est promue
  (l'ancienne passe en `archivee`) ; recalée, elle est marquée `recalee` et la production
  ne change pas ;
- un retour arrière remet en service la version d'avant, en une commande.
Chaque changement de version en service est une ligne de `promotions` (qui, quand, pourquoi).
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path

import psycopg

from gazette.journal import evenement

PIPELINE = "pipeline (merge sur main)"


class ErreurRegistre(Exception):
    pass


def empreinte_parametres(parametres: dict) -> str:
    return hashlib.sha256(json.dumps(parametres, sort_keys=True).encode()).hexdigest()


def etat_git(racine: Path) -> tuple[str | None, str | None]:
    """(branche, commit) du dépôt monté dans `racine`, lus dans .git sans lancer git.

    (None, None) si ce n'est pas un dépôt git lisible : on ne conclut alors rien.
    """
    git = racine / ".git"
    try:
        tete = (git / "HEAD").read_text().strip()
    except OSError:
        return None, None
    if not tete.startswith("ref: "):
        return "(détachée)", tete[:40]
    ref = tete[5:]
    branche = ref.removeprefix("refs/heads/")
    try:
        return branche, (git / ref).read_text().strip()
    except OSError:
        pass
    try:  # référence rangée dans packed-refs
        for ligne in (git / "packed-refs").read_text().splitlines():
            if ligne.endswith(" " + ref):
                return branche, ligne.split()[0]
    except OSError:
        pass
    return branche, None


def en_service(conn: psycopg.Connection) -> dict | None:
    return conn.execute("SELECT * FROM versions_modele WHERE statut = 'production'").fetchone()


def versions(conn: psycopg.Connection) -> list[dict]:
    return conn.execute("SELECT * FROM versions_modele ORDER BY numero").fetchall()


def historique(conn: psycopg.Connection, limite: int = 10) -> list[dict]:
    return conn.execute(
        "SELECT * FROM promotions ORDER BY le DESC, id DESC LIMIT %s", (limite,)
    ).fetchall()


def _journaliser(conn, le, action, version, precedente, par_qui, motif) -> None:
    conn.execute(
        """
        INSERT INTO promotions (le, action, version, precedente, par_qui, motif)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (le, action, version, precedente, par_qui, motif),
    )
    evenement(
        logging.WARNING if action in ("retour_arriere", "recalage") else logging.INFO,
        f"modele_{action}",
        version=version,
        precedente=precedente,
        par_qui=par_qui,
        motif=motif,
    )


def _creer(conn, parametres, statut, maintenant, par_qui, commit) -> dict:
    numero = conn.execute(
        "SELECT coalesce(max(numero), 0) + 1 AS n FROM versions_modele"
    ).fetchone()["n"]
    return conn.execute(
        """
        INSERT INTO versions_modele (version, numero, empreinte, parametres, statut, commit_git,
            creee_le, promue_le, par_qui)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *
        """,
        (f"v{numero}", numero, empreinte_parametres(parametres), json.dumps(parametres), statut,
         commit, maintenant, maintenant if statut == "production" else None, par_qui),
    ).fetchone()  # fmt: skip


def preparer_version(
    conn: psycopg.Connection,
    parametres_depot: dict,
    maintenant: datetime,
    branche: str | None = None,
    commit: str | None = None,
) -> tuple[dict, str]:
    """La version que le run du jour doit utiliser, et pourquoi.

    - registre vide : les paramètres du dépôt deviennent la v1, en production ;
    - paramètres du dépôt déjà connus (en service, archivés ou recalés) : la version en
      service, sans rien promouvoir (un retour arrière n'est donc pas annulé le lendemain) ;
    - paramètres nouveaux, dépôt sur `main` : nouvelle version `candidat`, évaluée par ce run ;
    - paramètres nouveaux, dépôt sur une autre branche : ignorés (une PR non mergée ne doit
      jamais être mise en service), la version en service tourne.
    """
    with conn.transaction():
        conn.execute("LOCK TABLE versions_modele IN SHARE ROW EXCLUSIVE MODE")
        production = en_service(conn)
        if production is None and not versions(conn):
            v1 = _creer(conn, parametres_depot, "production", maintenant, "initialisation", commit)
            # Le dernier run réussi avec ces mêmes paramètres est celui qui l'a « qualifiée ».
            conn.execute(
                """
                UPDATE versions_modele SET run_id = (
                    SELECT run_id FROM runs WHERE statut = 'reussi' AND parametres = %s::jsonb
                    ORDER BY debut DESC LIMIT 1)
                WHERE version = %s
                """,
                (json.dumps(parametres_depot), v1["version"]),
            )
            motif = "paramètres de config/clustering.yaml au TD 5"
            _journaliser(
                conn, maintenant, "initialisation", v1["version"], None, "initialisation", motif
            )
            return en_service(conn), "initialisation : v1 en service"
        if production is None:
            raise ErreurRegistre(
                "aucune version en production : `gazette modele promouvoir VERSION`"
            )

        connue = conn.execute(
            "SELECT * FROM versions_modele WHERE empreinte = %s",
            (empreinte_parametres(parametres_depot),),
        ).fetchone()
        if connue is not None:
            if connue["version"] == production["version"]:
                return production, f"{production['version']} en service"
            return production, (
                f"config du dépôt = {connue['version']} ({connue['statut']}) : déjà connue, "
                f"pas de promotion automatique ; {production['version']} reste en service"
            )
        if branche is not None and branche != "main":
            evenement(logging.WARNING, "config_hors_main_ignoree", branche=branche)
            return production, (
                f"config du dépôt modifiée sur la branche « {branche} », pas sur main : "
                f"ignorée ; {production['version']} reste en service"
            )
        candidat = _creer(conn, parametres_depot, "candidat", maintenant, PIPELINE, commit)
        evenement(logging.INFO, "modele_candidat", version=candidat["version"], commit=commit)
        return candidat, f"nouveaux paramètres sur main : {candidat['version']} candidate"


def promouvoir(
    conn: psycopg.Connection,
    version: str,
    par_qui: str,
    maintenant: datetime,
    motif: str | None = None,
    action: str = "promotion",
    run_id: str | None = None,
) -> dict:
    """Met `version` en production ; l'actuelle passe en `archivee`. Tracé dans `promotions`."""
    with conn.transaction():
        cible = conn.execute(
            "SELECT * FROM versions_modele WHERE version = %s FOR UPDATE", (version,)
        ).fetchone()
        if cible is None:
            raise ErreurRegistre(f"version inconnue : {version}")
        actuelle = en_service(conn)
        if actuelle and actuelle["version"] == version:
            raise ErreurRegistre(f"{version} est déjà en service")
        if actuelle:
            conn.execute(
                "UPDATE versions_modele SET statut = 'archivee' WHERE version = %s",
                (actuelle["version"],),
            )
        conn.execute(
            """
            UPDATE versions_modele SET statut = 'production', promue_le = %s, par_qui = %s,
                run_id = coalesce(%s, run_id)
            WHERE version = %s
            """,
            (maintenant, par_qui, run_id, version),
        )
        _journaliser(conn, maintenant, action, version,
                     actuelle["version"] if actuelle else None, par_qui, motif)  # fmt: skip
    return en_service(conn)


def recaler(
    conn: psycopg.Connection, version: str, run_id: str, maintenant: datetime, motif: str
) -> None:
    """Une candidate qui n'a pas passé les seuils : `recalee`, la production ne bouge pas."""
    with conn.transaction():
        conn.execute(
            "UPDATE versions_modele SET statut = 'recalee', run_id = %s WHERE version = %s",
            (run_id, version),
        )
        production = en_service(conn)
        _journaliser(conn, maintenant, "recalage", version,
                     production["version"] if production else None, PIPELINE, motif)  # fmt: skip


def retour_arriere(
    conn: psycopg.Connection, par_qui: str, maintenant: datetime, motif: str | None = None
) -> dict:
    """Remet en service la version qui tournait juste avant l'actuelle.

    La « précédente » est lue dans `promotions` : la ligne qui a mis l'actuelle en service.
    Deux retours arrière de suite reviennent donc à la version de départ.
    """
    actuelle = en_service(conn)
    if actuelle is None:
        raise ErreurRegistre("aucune version en service")
    ligne = conn.execute(
        """
        SELECT precedente FROM promotions
        WHERE version = %s AND action IN ('promotion', 'retour_arriere')
        ORDER BY le DESC, id DESC LIMIT 1
        """,
        (actuelle["version"],),
    ).fetchone()
    if ligne is None or ligne["precedente"] is None:
        raise ErreurRegistre(f"{actuelle['version']} n'a pas de version précédente")
    return promouvoir(
        conn,
        ligne["precedente"],
        par_qui,
        maintenant,
        motif or f"retour arrière depuis {actuelle['version']}",
        action="retour_arriere",
    )
