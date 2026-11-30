"""Nettoyage (TD 4) : des items bruts à `articles_propres` et `rejets`.

À chaque passage :
1. on repère les items de articles_bruts/ pas encore traités (leur id n'est ni dans
   `articles_propres` ni dans `rejets`) : relancer le nettoyage ne traite rien deux fois ;
2. on les normalise (gazette.normalisation) ;
3. on applique les règles d'exclusion dans l'ordre (gazette.regles), puis le dédoublonnage
   contre les articles déjà gardés ;
4. chaque item va dans UNE table : `articles_propres` s'il est gardé, `rejets` sinon, avec
   l'identifiant de la règle et le détail.
Les items sont traités du plus ancien au plus récent : en cas de doublon, on garde le premier.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg

from gazette.journal import evenement
from gazette.normalisation import normaliser_item, titre_normalise
from gazette.regles import Dedoublonneur, Regles


def _deja_traites(conn: psycopg.Connection) -> set[str]:
    lignes = conn.execute("SELECT id FROM articles_propres UNION ALL SELECT id FROM rejets")
    return {r["id"] for r in lignes}


def _gardes_recents(conn: psycopg.Connection, depuis: datetime) -> list[dict]:
    """Articles déjà gardés récemment : la mémoire du dédoublonnage entre deux passages."""
    return conn.execute(
        """
        SELECT id, source, titre, publie_le FROM articles_propres
        WHERE publie_le >= %s ORDER BY publie_le, id
        """,
        (depuis,),
    ).fetchall()


def _ordre(item: dict) -> tuple:
    minimum = datetime.min.replace(tzinfo=UTC)
    return (
        item["recupere_le"] or minimum,
        item["publie_le"] or minimum,
        item["source"],
        item["id"],
    )


def nettoyer(
    conn: psycopg.Connection,
    base: Path,
    regles: Regles | None = None,
    maintenant: datetime | None = None,
) -> dict:
    """Traite les nouveaux items bruts et renvoie les compteurs du passage."""
    t0 = time.monotonic()
    regles = regles or Regles()
    maintenant = maintenant or datetime.now(UTC)
    traites = _deja_traites(conn)

    # 1. Les nouveaux fichiers : le nom du fichier est l'id, inutile de l'ouvrir pour savoir.
    nouveaux, illisibles = [], []
    for fichier in sorted(base.glob("*/*.json")):
        if fichier.stem in traites:
            continue
        try:
            brut = json.loads(fichier.read_text(encoding="utf-8"))
            item = normaliser_item(brut)
            item["fichier_brut"] = str(fichier.relative_to(base))
            nouveaux.append(item)
        except (OSError, ValueError, KeyError) as e:
            illisibles.append(str(fichier.relative_to(base)))
            evenement(logging.ERROR, "item_illisible", fichier=str(fichier), erreur=repr(e))
    nouveaux.sort(key=_ordre)

    # 2. La mémoire des doublons : articles gardés dans la fenêtre de comparaison.
    dedoublonneur = Dedoublonneur(regles.parametres)
    fenetre = timedelta(hours=regles.parametres["fenetre_doublon_heures"])
    for garde in _gardes_recents(conn, maintenant - 2 * fenetre):
        dedoublonneur.garder(garde)

    # 3. Les règles, puis le rangement.
    gardes, rejetes = [], []
    for item in nouveaux:
        rejet = regles.evaluer(item) or dedoublonneur.verifier(item)
        if rejet:
            rejetes.append((item, rejet))
        else:
            dedoublonneur.garder(item)
            gardes.append(item)

    with conn.transaction():
        for item in gardes:
            conn.execute(
                """
                INSERT INTO articles_propres (id, source, lien, titre, resume, publie_le,
                    recupere_le, rubrique, titre_normalise, fichier_brut, traite_le)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    item["id"], item["source"], item["lien"], item["titre"], item["resume"],
                    item["publie_le"], item["recupere_le"], item.get("rubrique"),
                    titre_normalise(item["titre"]), item["fichier_brut"], maintenant,
                ),
            )  # fmt: skip
        for item, rejet in rejetes:
            conn.execute(
                """
                INSERT INTO rejets (id, source, lien, titre, publie_le, regle, detail,
                    fichier_brut, traite_le)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    item["id"], item["source"], item.get("lien"), item.get("titre"),
                    item.get("publie_le"), rejet.regle, rejet.detail, item["fichier_brut"],
                    maintenant,
                ),
            )  # fmt: skip

    par_regle = Counter(rejet.regle for _, rejet in rejetes)
    compteurs = {
        "entres": len(nouveaux),
        "gardes": len(gardes),
        "rejetes": len(rejetes),
        "illisibles": len(illisibles),
        "par_regle": dict(par_regle.most_common()),
        "par_source": {
            source: {
                "entres": sum(1 for i in nouveaux if i["source"] == source),
                "rejetes": sum(1 for i, _ in rejetes if i["source"] == source),
            }
            for source in sorted({i["source"] for i in nouveaux})
        },
        "duree_ms": int((time.monotonic() - t0) * 1000),
    }
    evenement(logging.INFO, "nettoyage_termine", **compteurs)
    return compteurs
