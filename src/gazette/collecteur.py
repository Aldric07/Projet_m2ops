"""Collecteur multi-sources : fait le tour des sources actives de la table `sources`.

Pour chaque source : requête polie (User-Agent, ETag / Last-Modified, timeout), lecture du flux,
écriture des items sans doublon dans articles_bruts/, mise à jour de la table `sources`,
une ligne de journal JSON et une ligne dans `collectes`.

Une erreur passagère est réessayée avec une attente croissante ; au 3e échec consécutif, la
source est mise en sommeil. Les sources sont traitées l'une après l'autre (jamais deux
requêtes en même temps), et une source en erreur n'arrête jamais les autres.

Si c'est la **machine** qui n'a plus de réseau (Mac en veille, Wi-Fi coupé : aucun nom de
domaine ne se résout), les sources n'y sont pour rien : le passage s'arrête sans compter
d'échec à personne (incident du 01/12, où les 11 sources s'étaient endormies ainsi).
"""

from __future__ import annotations

import logging
import socket
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import psycopg

from gazette import db
from gazette.flux import FluxIllisible, lire_flux
from gazette.http import (
    DELAI_INITIAL_S,
    TENTATIVES,
    ErreurTelechargement,
    ErreurTransitoire,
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

Sonde = Callable[[list[str]], bool]


class ReseauIndisponible(Exception):
    """La machine n'a plus de réseau : l'erreur ne doit pas être comptée à la source."""


def resolution_dns(hotes: list[str]) -> bool:
    """Vrai si au moins un des `hotes` se résout : la machine a du réseau.

    Un seul nom qui ne se résout pas, c'est un problème de la source (domaine disparu) ;
    aucun, c'est la machine qui est coupée.
    """
    for hote in hotes:
        try:
            socket.getaddrinfo(hote, 443)
            return True
        except OSError:
            continue
    return not hotes  # sans source à contacter, rien à conclure


def _hotes(sources: list[dict]) -> list[str]:
    return sorted({h for s in sources if (h := urlsplit(s["url_flux"]).hostname)})


def collecter_source(
    conn: psycopg.Connection,
    source: dict,
    base: Path,
    *,
    tentatives: int = TENTATIVES,
    delai: float = DELAI_INITIAL_S,
    dormir: Callable[[float], None] = time.sleep,
    reseau_ok: Callable[[], bool] | None = None,
) -> dict:
    """Collecte une source et renvoie le résumé du passage.

    Une erreur transitoire (503, timeout…) est réessayée `tentatives` fois, avec une attente
    croissante. Si la source échoue quand même, son compteur d'échecs monte ; au seuil, elle
    est mise en sommeil (statut « sommeil », journal en ERROR).
    `tentatives`, `delai` et `dormir` sont des paramètres pour que les tests n'attendent pas.

    Après une erreur de connexion (sans code HTTP), `reseau_ok` vérifie que la machine a
    encore du réseau ; sinon ReseauIndisponible est levée et rien n'est compté à la source.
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
        if (
            isinstance(e, ErreurTransitoire)
            and e.statut is None
            and reseau_ok is not None
            and not reseau_ok()
        ):
            raise ReseauIndisponible(f"{type(e).__name__}: {e}") from e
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
    conn: psycopg.Connection,
    base: Path,
    noms: list[str] | None = None,
    *,
    sonde: Sonde = resolution_dns,
    **options,
) -> dict:
    """Collecte toutes les sources actives (ou seulement `noms`) et renvoie les compteurs.

    `options` (tentatives, delai, dormir) sont transmises à chaque source.
    `mises_en_sommeil` liste les sources endormies pendant ce passage : la commande
    `gazette collecter` s'en sert pour finir en erreur, afin que quelqu'un le voie.

    `sonde` dit si la machine a du réseau (par défaut : un des noms de domaine des sources se
    résout-il ?). Elle est appelée avant le passage, puis après chaque erreur de connexion.
    Sans réseau, le passage s'arrête : `hors_ligne` vaut True et `non_collectees` liste les
    sources laissées de côté, sans échec compté ni ligne dans `collectes`.
    """
    t0 = time.monotonic()
    sources = db.sources_actives(conn, noms)
    hotes = _hotes(sources)

    def reseau_ok() -> bool:
        return sonde(hotes)

    resumes: list[dict] = []
    hors_ligne = False
    if sources and not reseau_ok():
        hors_ligne = True
    else:
        for source in sources:
            try:
                resumes.append(collecter_source(conn, source, base, reseau_ok=reseau_ok, **options))
            except ReseauIndisponible:
                hors_ligne = True
                break

    traitees = {r["source"] for r in resumes}
    non_collectees = [s["nom"] for s in sources if s["nom"] not in traitees]
    if hors_ligne:
        evenement(
            logging.ERROR,
            "reseau_indisponible",
            non_collectees=non_collectees,
            hotes_testes=len(hotes),
        )

    compteurs = {
        "sources": len(resumes),
        **{statut: sum(r["statut"] == statut for r in resumes) for statut in STATUTS},
        "recus": sum(r["recus"] for r in resumes),
        "ecrits": sum(r["ecrits"] for r in resumes),
        "ignores": sum(r["ignores"] for r in resumes),
        "duree_ms": int((time.monotonic() - t0) * 1000),
        "mises_en_sommeil": [r["source"] for r in resumes if r["statut"] == "sommeil"],
        "hors_ligne": hors_ligne,
        "non_collectees": non_collectees if hors_ligne else [],
    }
    evenement(logging.INFO, "collecte_terminee", **compteurs)
    return compteurs
