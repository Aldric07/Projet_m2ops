"""Accès à PostgreSQL : migrations versionnées et table `sources`."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

# Verrou consultatif : deux `gazette migrate` lancés en même temps ne se marchent pas dessus.
VERROU_MIGRATIONS = 4_242_001


def connecter(url: str) -> psycopg.Connection:
    """Ouvre une connexion : lignes en dictionnaires, autocommit.

    Avec autocommit, chaque `with conn.transaction():` est une vraie transaction, et aucune
    transaction implicite ne reste ouverte pendant une longue boucle de collecte.
    """
    return psycopg.connect(url, row_factory=dict_row, autocommit=True)


def _fichiers_migrations() -> list[tuple[str, str]]:
    """(version, SQL) de chaque migration, triées par nom : 001 < 002 < 003…

    `importlib.resources` trouve les fichiers aussi quand le paquet est installé (image Docker).
    """
    dossier = resources.files("gazette") / "migrations"
    fichiers = sorted(f for f in dossier.iterdir() if f.name.endswith(".sql"))
    return [(f.name.removesuffix(".sql"), f.read_text(encoding="utf-8")) for f in fichiers]


def migrer(conn: psycopg.Connection) -> list[str]:
    """Applique, dans l'ordre, les migrations pas encore appliquées.

    Tout se passe dans une seule transaction : en cas d'erreur, rien n'est appliqué.
    Renvoie les versions appliquées (liste vide si la base était déjà à jour).
    """
    appliquees: list[str] = []
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (VERROU_MIGRATIONS,))
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version      TEXT        PRIMARY KEY,
                appliquee_le TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        deja = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
        for version, sql in _fichiers_migrations():
            if version in deja:
                continue
            conn.execute(sql)
            conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
            appliquees.append(version)
    return appliquees


@dataclass(frozen=True)
class SourceCsv:
    """Une ligne de sources.csv, réduite à ce dont la table `sources` a besoin."""

    nom: str
    type: str
    region: str
    url_flux: str
    collecter: bool


def lire_sources_csv(chemin: Path) -> list[SourceCsv]:
    """Lit sources.csv. L'URL du flux est le premier mot de la colonne `acces`."""
    with chemin.open(encoding="utf-8", newline="") as f:
        return [
            SourceCsv(
                nom=row["nom"].strip(),
                type=row["type"].strip(),
                region=row["region"].strip(),
                url_flux=row["acces"].split()[0],
                collecter=row.get("collecte", "oui").strip().lower() != "non",
            )
            for row in csv.DictReader(f)
        ]


def synchroniser_sources(conn: psycopg.Connection, sources: list[SourceCsv]) -> None:
    """Reporte sources.csv dans la table `sources`.

    - Une nouvelle source est créée active (sauf `collecte = non`).
    - Une source existante voit son type, sa région et son URL mis à jour, mais garde son état
      (compteurs, ETag, sommeil), qui appartient au collecteur.
    - `collecte = non` désactive une source ; une resynchronisation ne réveille jamais une
      source en sommeil (`actif = sources.actif AND EXCLUDED.actif`).
    """
    with conn.transaction():
        for s in sources:
            conn.execute(
                """
                INSERT INTO sources (nom, type, region, url_flux, actif)
                VALUES (%(nom)s, %(type)s, %(region)s, %(url)s, %(collecter)s)
                ON CONFLICT (nom) DO UPDATE SET
                    type = EXCLUDED.type,
                    region = EXCLUDED.region,
                    url_flux = EXCLUDED.url_flux,
                    actif = sources.actif AND EXCLUDED.actif
                """,
                {
                    "nom": s.nom,
                    "type": s.type,
                    "region": s.region,
                    "url": s.url_flux,
                    "collecter": s.collecter,
                },
            )


# --- Collecteur : lecture des sources actives et enregistrement de chaque passage ---------


def sources_actives(conn: psycopg.Connection, noms: list[str] | None = None) -> list[dict]:
    """Les sources à collecter, par ordre alphabétique ; éventuellement limitées à `noms`."""
    requete = "SELECT * FROM sources WHERE actif"
    parametres: list = []
    if noms:
        requete += " AND nom = ANY(%s)"
        parametres.append(noms)
    return conn.execute(requete + " ORDER BY nom", parametres).fetchall()


def enregistrer_reussite(
    conn: psycopg.Connection,
    nom: str,
    quand: datetime,
    etag: str | None,
    last_modified: str | None,
) -> None:
    """Passage réussi (y compris 304) : compteur d'échecs remis à 0, validateurs mis à jour."""
    with conn.transaction():
        conn.execute(
            """
            UPDATE sources SET derniere_reussite = %s, derniere_tentative = %s,
                echecs_consecutifs = 0, derniere_erreur = NULL,
                etag = %s, last_modified = %s
            WHERE nom = %s
            """,
            (quand, quand, etag, last_modified, nom),
        )


SEUIL_SOMMEIL = 3  # échecs consécutifs avant la mise en sommeil


def enregistrer_echec(
    conn: psycopg.Connection,
    nom: str,
    quand: datetime,
    erreur: str,
    seuil_sommeil: int = SEUIL_SOMMEIL,
) -> tuple[int, bool]:
    """Passage en échec : compteur d'échecs + 1, et mise en sommeil au seuil.

    Renvoie (échecs consécutifs, la source vient-elle d'être mise en sommeil ?).
    Dans un UPDATE, les colonnes à droite du `=` gardent leur ancienne valeur :
    d'où `echecs_consecutifs + 1` répété dans chaque condition.
    """
    with conn.transaction():
        ligne = conn.execute(
            """
            UPDATE sources SET
                derniere_tentative = %(quand)s,
                derniere_erreur = %(erreur)s,
                echecs_consecutifs = echecs_consecutifs + 1,
                actif = echecs_consecutifs + 1 < %(seuil)s,
                en_sommeil_depuis = CASE WHEN echecs_consecutifs + 1 >= %(seuil)s
                                         THEN %(quand)s ELSE en_sommeil_depuis END
            WHERE nom = %(nom)s
            RETURNING echecs_consecutifs, actif
            """,
            {"quand": quand, "erreur": erreur[:500], "seuil": seuil_sommeil, "nom": nom},
        ).fetchone()
    return ligne["echecs_consecutifs"], not ligne["actif"]


def reactiver_source(conn: psycopg.Connection, nom: str) -> bool:
    """Réveille une source en sommeil (à la main). Renvoie False si la source n'existe pas."""
    with conn.transaction():
        curseur = conn.execute(
            """
            UPDATE sources SET actif = TRUE, echecs_consecutifs = 0, en_sommeil_depuis = NULL
            WHERE nom = %s
            """,
            (nom,),
        )
    return curseur.rowcount == 1


def journaliser_collecte(conn: psycopg.Connection, resume: dict) -> None:
    """Une ligne dans `collectes` pour ce passage de cette source."""
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO collectes
                (source, debut, statut, http, recus, ecrits, ignores, duree_ms, erreur)
            VALUES (%(source)s, %(debut)s, %(statut)s, %(http)s, %(recus)s, %(ecrits)s,
                    %(ignores)s, %(duree_ms)s, %(erreur)s)
            """,
            resume,
        )


def etat_sources(conn: psycopg.Connection) -> list[dict]:
    """Une ligne par source : état, dernière réussite, erreur, articles écrits, mises en sommeil."""
    return conn.execute(
        """
        SELECT s.nom, s.type, s.actif, s.echecs_consecutifs, s.derniere_reussite,
               s.derniere_erreur, s.en_sommeil_depuis,
               COALESCE(SUM(c.ecrits), 0)                      AS articles_ecrits,
               COUNT(c.id) FILTER (WHERE c.statut = 'sommeil') AS mises_en_sommeil
        FROM sources s LEFT JOIN collectes c ON c.source = s.nom
        GROUP BY s.nom
        ORDER BY s.type, s.nom
        """
    ).fetchall()
