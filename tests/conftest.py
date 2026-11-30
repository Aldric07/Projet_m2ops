"""Fixtures partagées : une base PostgreSQL de test, séparée des vraies données.

Les tests de base de données tournent si TEST_DATABASE_URL pointe vers un serveur Postgres
(n'importe quelle base de ce serveur : la base `gazette_test` est créée à côté).
Sans cette variable, ils sont sautés ; avec GAZETTE_EXIGER_BDD=1 (en CI), ils échouent.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from gazette import db

BASE_TEST = "gazette_test"


def _url_base(url: str, base: str) -> str:
    """Même serveur, même utilisateur, autre base."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, f"/{base}", p.query, ""))


@pytest.fixture(scope="session")
def url_bdd() -> str:
    """Recrée la base `gazette_test`, y applique les migrations et renvoie son adresse."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        if os.environ.get("GAZETTE_EXIGER_BDD"):
            pytest.fail("TEST_DATABASE_URL manquant alors que GAZETTE_EXIGER_BDD est défini")
        pytest.skip("TEST_DATABASE_URL non défini : tests PostgreSQL ignorés")

    # CREATE DATABASE refuse de tourner dans une transaction : autocommit obligatoire.
    with psycopg.connect(_url_base(url, "postgres"), autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {BASE_TEST} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {BASE_TEST}")

    url_test = _url_base(url, BASE_TEST)
    with db.connecter(url_test) as conn:
        db.migrer(conn)
    return url_test


@pytest.fixture
def conn(url_bdd):
    """Une connexion à la base de test, tables vidées avant chaque test."""
    with db.connecter(url_bdd) as c:
        c.execute("TRUNCATE collectes, sources")
        yield c
