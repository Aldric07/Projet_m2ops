"""Accès à PostgreSQL : migrations versionnées et table `sources`."""

from __future__ import annotations

import csv
from dataclasses import dataclass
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
