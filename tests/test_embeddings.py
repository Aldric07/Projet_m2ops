"""Embeddings : cache en base, normalisation, et le test sur dix articles demandé par le TD 5."""

import os
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from gazette.embeddings import (
    EncodeurHachage,
    EncodeurSentenceTransformers,
    articles_de_la_fenetre,
    normaliser,
    texte_article,
    vectoriser,
)

MAINTENANT = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
DIX_TITRES = [
    "Rima Hassan condamnée à six mois de prison avec sursis",
    "Apologie du terrorisme : Rima Hassan condamnée avec sursis",
    "Nicolas Sarkozy reconnu coupable dans l'affaire du financement libyen",
    "Financement libyen : la cour d'appel condamne Nicolas Sarkozy",
    "Espagne : la droite remporte les élections législatives",
    "Élections en Espagne : Pedro Sanchez démissionne",
    "Coupe de France : le tirage au sort des 32es de finale",
    "Rugby : le XV de France bat l'Afrique du Sud",
    "Météo : jusqu'à -5 degrés dans les Alpes-Maritimes",
    "Grève dans les transports : à quoi s'attendre mardi",
]


def inserer_articles(conn, titres, publie=MAINTENANT - timedelta(hours=2)):
    conn.execute("INSERT INTO sources (nom, type, url_flux) VALUES ('Test', 'PQN', 'https://x')")
    for i, titre in enumerate(titres):
        conn.execute(
            """
            INSERT INTO articles_propres (id, source, lien, titre, resume, publie_le,
                recupere_le, titre_normalise, fichier_brut, traite_le)
            VALUES (%s, 'Test', %s, %s, '', %s, %s, '', 'x.json', %s)
            """,
            (f"a{i:02d}", f"https://x/{i}", titre, publie, MAINTENANT, MAINTENANT),
        )
    return articles_de_la_fenetre(conn, MAINTENANT - timedelta(hours=24), MAINTENANT)


def test_dix_articles_vectorises_puis_lus_dans_le_cache(conn):
    articles = inserer_articles(conn, DIX_TITRES)
    encodeur = EncodeurHachage()

    premier = vectoriser(conn, articles, encodeur)
    second = vectoriser(conn, articles, encodeur)

    assert (premier.calcules, premier.en_cache) == (10, 0)
    assert (second.calcules, second.en_cache) == (0, 10)  # rien n'est recalculé
    assert premier.matrice.shape == (10, 64)
    assert np.allclose(np.linalg.norm(premier.matrice, axis=1), 1.0)
    assert np.allclose(premier.matrice, second.matrice)
    n = conn.execute("SELECT count(*) AS n FROM embeddings").fetchone()["n"]
    assert n == 10


def test_seuls_les_nouveaux_articles_sont_calcules(conn):
    articles = inserer_articles(conn, DIX_TITRES)
    vectoriser(conn, articles[:6], EncodeurHachage())

    resultat = vectoriser(conn, articles, EncodeurHachage())

    assert (resultat.calcules, resultat.en_cache) == (4, 6)


def test_fenetre_de_24_heures(conn):
    inserer_articles(conn, DIX_TITRES[:2])
    conn.execute(
        "UPDATE articles_propres SET publie_le = publie_le - interval '2 days' WHERE id = 'a01'"
    )

    articles = articles_de_la_fenetre(conn, MAINTENANT - timedelta(hours=24), MAINTENANT)

    assert [a["id"] for a in articles] == ["a00"]


def test_aucun_article():
    from gazette.embeddings import Vecteurs  # noqa: F401 — l'import suffit à vérifier l'API

    assert normaliser(np.zeros((0, 3))).shape == (0, 3)


def test_texte_article():
    assert texte_article({"titre": "Titre", "resume": "Résumé."}) == "Titre. Résumé."
    assert texte_article({"titre": "Titre", "resume": ""}) == "Titre"


def test_encodeur_hachage_rapproche_les_titres_proches():
    v = EncodeurHachage().encoder(DIX_TITRES[:3])

    proche, loin = float(v[0] @ v[1]), float(v[0] @ v[2])
    assert proche > loin


@pytest.mark.skipif(
    not os.environ.get("GAZETTE_TESTER_MODELE"),
    reason="vrai modèle (~470 Mo à télécharger) : GAZETTE_TESTER_MODELE=1 pour le lancer",
)
def test_vrai_modele_sur_dix_articles():
    encodeur = EncodeurSentenceTransformers(
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
    )

    v = encodeur.encoder(DIX_TITRES)

    assert v.shape == (10, 384)
    assert np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-5)
    # Les deux titres sur Rima Hassan sont plus proches entre eux que d'un titre sur le rugby.
    assert float(v[0] @ v[1]) > float(v[0] @ v[7])
    assert float(v[2] @ v[3]) > float(v[2] @ v[8])  # idem pour Sarkozy face à la météo
