"""Migrations versionnées et table `sources` (vrai PostgreSQL, base `gazette_test`)."""

from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest

from gazette import db

SOURCES_CSV = Path(__file__).parent.parent / "sources.csv"


def source(conn, nom: str) -> dict:
    return conn.execute("SELECT * FROM sources WHERE nom = %s", (nom,)).fetchone()


def synchroniser_csv(conn) -> None:
    db.synchroniser_sources(conn, db.lire_sources_csv(SOURCES_CSV))


def une_source(url: str = "https://exemple.test/rss", collecter: bool = True) -> db.SourceCsv:
    return db.SourceCsv(
        nom="Exemple", type="PQR", region="Bretagne", url_flux=url, collecter=collecter
    )


# --- Migrations ---------------------------------------------------------------


def test_migrations_idempotentes(conn):
    assert db.migrer(conn) == []  # la fixture a déjà tout appliqué


def test_versions_enregistrees(conn):
    versions = [
        r["version"] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
    ]

    assert versions == [
        "001_schema_initial",
        "002_sources",
        "003_collectes",
        "004_articles_propres",
        "005_controles",
        "006_themes",
        "007_evaluation",
    ]


# --- Lecture de sources.csv (sans base) ------------------------------------------


def test_lire_sources_csv():
    sources = {s.nom: s for s in db.lire_sources_csv(SOURCES_CSV)}

    assert len(sources) == 11
    assert sources["La Croix"].url_flux == "https://www.la-croix.com/feeds/rss/site.xml"
    assert sources["La Croix"].type == "PQN"
    assert all(s.collecter for s in sources.values())


# --- Synchronisation -------------------------------------------------------------


def test_synchroniser_cree_11_sources_actives(conn):
    synchroniser_csv(conn)

    assert conn.execute("SELECT count(*) AS n FROM sources WHERE actif").fetchone()["n"] == 11


def test_resynchroniser_ne_reveille_pas(conn):
    synchroniser_csv(conn)
    conn.execute("UPDATE sources SET actif = FALSE WHERE nom = 'Sud Ouest'")

    synchroniser_csv(conn)

    assert source(conn, "Sud Ouest")["actif"] is False


def test_collecte_non_cree_inactive(conn):
    db.synchroniser_sources(conn, [une_source(collecter=False)])

    assert source(conn, "Exemple")["actif"] is False


def test_resynchroniser_garde_l_etat(conn):
    synchroniser_csv(conn)
    conn.execute(
        "UPDATE sources SET echecs_consecutifs = 2, etag = '\"abc\"' WHERE nom = 'La Croix'"
    )

    synchroniser_csv(conn)

    etat = source(conn, "La Croix")
    assert (etat["echecs_consecutifs"], etat["etag"]) == (2, '"abc"')


def test_url_mise_a_jour(conn):
    db.synchroniser_sources(conn, [une_source("https://exemple.test/ancien")])
    db.synchroniser_sources(conn, [une_source("https://exemple.test/nouveau")])

    assert source(conn, "Exemple")["url_flux"] == "https://exemple.test/nouveau"


# --- Contraintes du schéma -----------------------------------------------------


def test_type_invalide_refuse(conn):
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO sources (nom, type, url_flux) VALUES ('X', 'XYZ', 'http://x')")


def test_collecte_sans_source_refusee(conn):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute(
            "INSERT INTO collectes (source, debut, statut) VALUES ('Inconnue', now(), 'ok')"
        )


# --- Échecs et mise en sommeil ---------------------------------------------------


def echouer(conn, nom: str, fois: int) -> list[tuple[int, bool]]:
    quand = datetime.now(UTC)
    return [
        db.enregistrer_echec(conn, nom, quand, "ErreurTransitoire: HTTP 503") for _ in range(fois)
    ]


def test_sommeil_au_troisieme_echec(conn):
    db.synchroniser_sources(conn, [une_source()])

    assert echouer(conn, "Exemple", 3) == [(1, False), (2, False), (3, True)]
    etat = source(conn, "Exemple")
    assert etat["actif"] is False
    assert etat["en_sommeil_depuis"] is not None
    assert etat["derniere_erreur"] == "ErreurTransitoire: HTTP 503"


def test_deux_echecs_ne_suffisent_pas(conn):
    db.synchroniser_sources(conn, [une_source()])
    echouer(conn, "Exemple", 2)

    etat = source(conn, "Exemple")
    assert (etat["actif"], etat["en_sommeil_depuis"]) == (True, None)


def test_une_reussite_remet_a_zero_avant_le_seuil(conn):
    db.synchroniser_sources(conn, [une_source()])
    echouer(conn, "Exemple", 2)
    db.enregistrer_reussite(conn, "Exemple", datetime.now(UTC), None, None)

    assert echouer(conn, "Exemple", 1) == [(1, False)]


def test_erreur_tronquee_a_500_caracteres(conn):
    db.synchroniser_sources(conn, [une_source()])
    db.enregistrer_echec(conn, "Exemple", datetime.now(UTC), "x" * 2000)

    assert len(source(conn, "Exemple")["derniere_erreur"]) == 500


def test_reactiver_une_source_en_sommeil(conn):
    db.synchroniser_sources(conn, [une_source()])
    echouer(conn, "Exemple", 3)

    assert db.reactiver_source(conn, "Exemple") is True
    etat = source(conn, "Exemple")
    assert (etat["actif"], etat["echecs_consecutifs"], etat["en_sommeil_depuis"]) == (True, 0, None)


def test_reactiver_une_source_inconnue(conn):
    assert db.reactiver_source(conn, "Inconnue") is False


def test_etat_sources_compte_les_mises_en_sommeil(conn):
    db.synchroniser_sources(conn, [une_source()])
    conn.execute(
        "INSERT INTO collectes (source, debut, statut) VALUES"
        " ('Exemple', now(), 'echec'), ('Exemple', now(), 'sommeil')"
    )

    (ligne,) = db.etat_sources(conn)
    assert (ligne["nom"], ligne["mises_en_sommeil"]) == ("Exemple", 1)
