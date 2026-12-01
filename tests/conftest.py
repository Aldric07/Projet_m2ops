"""Fixtures partagées : une base PostgreSQL de test, séparée des vraies données.

Les tests de base de données tournent si TEST_DATABASE_URL pointe vers un serveur Postgres
(n'importe quelle base de ce serveur : la base `gazette_test` est créée à côté).
Sans cette variable, ils sont sautés ; avec GAZETTE_EXIGER_BDD=1 (en CI), ils échouent.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
        c.execute(
            "TRUNCATE collectes, relectures, promotions, versions_modele, articles_themes,"
            " themes, runs, embeddings, articles_propres, rejets, controles, metriques, sources"
        )
        yield c


# --- Faux serveur de flux : évite de dépendre d'Internet et des vrais éditeurs ---------


class FauxServeur:
    """Serveur HTTP local. Chaque chemin renvoie ce que décide sa fonction de réponse :
    `serveur.routes["/rss"] = lambda entetes: (200, {"ETag": '"v1"'}, b"<rss>…</rss>")`.
    Les requêtes reçues (chemin, en-têtes) sont gardées dans `serveur.requetes`.
    """

    def __init__(self) -> None:
        self.routes: dict[str, Callable[[dict], tuple[int, dict, bytes]]] = {}
        self.requetes: list[tuple[str, dict]] = []
        self.envois: list[tuple[str, bytes]] = []  # corps des POST reçus (alertes)
        serveur = self

        class Gestionnaire(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 (nom imposé par http.server)
                entetes = dict(self.headers)
                serveur.requetes.append((self.path, entetes))
                statut, entetes_reponse, corps = serveur.routes[self.path](entetes)
                self.send_response(statut)
                for cle, valeur in entetes_reponse.items():
                    self.send_header(cle, valeur)
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

            def do_POST(self):  # noqa: N802 — le webhook d'alerte : on garde le corps reçu
                longueur = int(self.headers.get("Content-Length", 0))
                serveur.envois.append((self.path, self.rfile.read(longueur)))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):  # pas de bruit dans la sortie des tests
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Gestionnaire)  # port libre au hasard
        self.url = f"http://127.0.0.1:{self._httpd.server_port}"
        # poll_interval court : l'arrêt du serveur à la fin du test prend 0,05 s au lieu de 0,5 s.
        threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        ).start()

    def nb_requetes(self, chemin: str) -> int:
        return sum(1 for p, _ in self.requetes if p == chemin)

    def arreter(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def serveur():
    s = FauxServeur()
    yield s
    s.arreter()


@pytest.fixture
def ajouter_source(conn):
    """Ajoute une source dans la table, pointant vers une URL donnée (le faux serveur)."""

    def _ajouter(nom: str, url: str, type_: str = "PQN") -> None:
        conn.execute(
            "INSERT INTO sources (nom, type, url_flux) VALUES (%s, %s, %s)", (nom, type_, url)
        )

    return _ajouter
