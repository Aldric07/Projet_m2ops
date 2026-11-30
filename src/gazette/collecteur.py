"""Collecteur multi-sources : fait le tour des sources actives de la table `sources`.

Pour chaque source : requête polie (User-Agent, ETag / Last-Modified, timeout), lecture du flux,
écriture des items sans doublon dans articles_bruts/, mise à jour de la table `sources`,
une ligne de journal JSON et une ligne dans `collectes`.

Une erreur passagère est réessayée avec une attente croissante ; au 3e échec consécutif, la
source est mise en sommeil. Les sources sont traitées l'une après l'autre (jamais deux
requêtes en même temps), et une source en erreur n'arrête jamais les autres.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from gazette import db
from gazette.flux import FluxIllisible, lire_flux
from gazette.http import (
    DELAI_INITIAL_S,
    TENTATIVES,
    ErreurTelechargement,
    avec_reprises,
    telecharger,
)
from gazette.journal import evenement
from gazette.stockage import ecrire_items

STATUTS = ("ok", "non_modifie", "echec", "sommeil")
NIVEAUX = {
    "ok": logging.INFO,
    "non_modifie": logging.INFO,
    "echec": logging.WARNING,
    "sommeil": logging.ERROR,  # quelqu'un doit le voir
}


def collecter_source(
    conn: psycopg.Connection,
    source: dict,
    base: Path,
    *,
    tentatives: int = TENTATIVES,
    delai: float = DELAI_INITIAL_S,
    dormir: Callable[[float], None] = time.sleep,
) -> dict:
    """Collecte une source et renvoie le résumé du passage.

    Une erreur transitoire (503, timeout…) est réessayée `tentatives` fois, avec une attente
    croissante. Si la source échoue quand même, son compteur d'échecs monte ; au seuil, elle
    est mise en sommeil (statut « sommeil », journal en ERROR).
    `tentatives`, `delai` et `dormir` sont des paramètres pour que les tests n'attendent pas.
    """
    nom = source["nom"]
    debut = datetime.now(UTC)
    t0 = time.monotonic()  # pour mesurer une durée : ne recule jamais, contrairement à l'horloge
    resume = {
        "source": nom,
        "debut": debut,
        "statut": "ok",
        "http": None,
        "recus": 0,
        "ecrits": 0,
        "ignores": 0,
        "erreur": None,
    }

    try:
        reponse = avec_reprises(
            lambda: telecharger(source["url_flux"], source["etag"], source["last_modified"]),
            tentatives=tentatives,
            delai=delai,
            dormir=dormir,
        )
        resume["http"] = reponse.statut
        if reponse.statut == 304:
            resume["statut"] = "non_modifie"
        else:
            items = lire_flux(reponse.contenu, nom, debut)
            resume["recus"] = len(items)
            resume["ecrits"], resume["ignores"] = ecrire_items(items, base)
        db.enregistrer_reussite(conn, nom, debut, reponse.etag, reponse.last_modified)

    except Exception as e:  # voulu : une source en erreur ne doit jamais arrêter les autres
        if isinstance(e, ErreurTelechargement):
            resume["http"] = e.statut
        elif not isinstance(e, FluxIllisible):
            # Ni un problème réseau ni un flux illisible : c'est un bug, il faut le voir.
            evenement(logging.ERROR, "erreur_inattendue", source=nom, erreur=repr(e))
        resume["erreur"] = f"{type(e).__name__}: {e}"
        echecs, en_sommeil = db.enregistrer_echec(conn, nom, debut, resume["erreur"])
        resume["echecs_consecutifs"] = echecs
        resume["statut"] = "sommeil" if en_sommeil else "echec"

    resume["duree_ms"] = int((time.monotonic() - t0) * 1000)
    db.journaliser_collecte(conn, resume)

    evenement(
        NIVEAUX[resume["statut"]],
        "source_collectee",
        **{k: v for k, v in resume.items() if k != "debut"},
    )
    return resume


def collecter_tout(
    conn: psycopg.Connection, base: Path, noms: list[str] | None = None, **options
) -> dict:
    """Collecte toutes les sources actives (ou seulement `noms`) et renvoie les compteurs.

    `options` (tentatives, delai, dormir) sont transmises à chaque source.
    `mises_en_sommeil` liste les sources endormies pendant ce passage : la commande
    `gazette collecter` s'en sert pour finir en erreur, afin que quelqu'un le voie.
    """
    t0 = time.monotonic()
    resumes = [
        collecter_source(conn, source, base, **options) for source in db.sources_actives(conn, noms)
    ]
    compteurs = {
        "sources": len(resumes),
        **{statut: sum(r["statut"] == statut for r in resumes) for statut in STATUTS},
        "recus": sum(r["recus"] for r in resumes),
        "ecrits": sum(r["ecrits"] for r in resumes),
        "ignores": sum(r["ignores"] for r in resumes),
        "duree_ms": int((time.monotonic() - t0) * 1000),
        "mises_en_sommeil": [r["source"] for r in resumes if r["statut"] == "sommeil"],
    }
    evenement(logging.INFO, "collecte_terminee", **compteurs)
    return compteurs
