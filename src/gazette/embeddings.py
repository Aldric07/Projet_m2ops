"""Embeddings (TD 5) : titre + extrait d'un article → un vecteur, avec un cache en base.

Un vecteur n'est calculé qu'une fois par article et par version de modèle (table
`embeddings`) : relancer le regroupement ne recalcule que les nouveaux articles.

L'encodeur réel (sentence-transformers) est importé seulement quand on s'en sert : les tests
et la CI utilisent `EncodeurHachage`, déterministe et sans téléchargement.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from datetime import datetime

import numpy as np
import psycopg

from gazette.normalisation import mots


def texte_article(article: dict) -> str:
    """Le texte vectorisé : le titre, puis l'extrait."""
    resume = (article.get("resume") or "").strip()
    return f"{article['titre']}. {resume}" if resume else article["titre"]


def normaliser(vecteurs: np.ndarray) -> np.ndarray:
    """Vecteurs de norme 1 : la distance euclidienne ordonne alors comme le cosinus."""
    normes = np.linalg.norm(vecteurs, axis=1, keepdims=True)
    return vecteurs / np.where(normes == 0, 1, normes)


class EncodeurSentenceTransformers:
    """Modèle sentence-transformers, à une révision épinglée (cf. config/clustering.yaml)."""

    def __init__(self, modele: str, revision: str, taille_lot: int = 64) -> None:
        self.nom, self.revision, self.taille_lot = modele, revision, taille_lot
        self._modele = None

    def encoder(self, textes: list[str]) -> np.ndarray:
        if self._modele is None:
            from sentence_transformers import SentenceTransformer  # lourd : import tardif

            options = {
                "revision": self.revision,
                "device": "cpu",
                "cache_folder": os.environ.get("GAZETTE_CACHE_MODELES"),
            }
            try:
                # D'abord sans réseau : le modèle est en cache après le premier téléchargement.
                # Sinon la bibliothèque interroge huggingface.co à chaque run, et un run lancé
                # au réveil de la machine, réseau pas encore prêt, se bloquait (constaté le 01/12).
                self._modele = SentenceTransformer(self.nom, local_files_only=True, **options)
            except OSError:
                self._modele = SentenceTransformer(self.nom, **options)  # premier téléchargement
        vecteurs = self._modele.encode(
            textes, batch_size=self.taille_lot, show_progress_bar=False, convert_to_numpy=True
        )
        return normaliser(np.asarray(vecteurs, dtype=np.float32))


class EncodeurHachage:
    """Encodeur de test : sac de mots haché en `dimensions` composantes, puis normalisé.

    Déterministe, instantané, sans modèle : deux titres qui partagent des mots ont des
    vecteurs proches, ce qui suffit à tester le cache et le regroupement.
    """

    nom = "test/hachage"
    revision = "v1"

    def __init__(self, dimensions: int = 64) -> None:
        self.dimensions = dimensions

    def encoder(self, textes: list[str]) -> np.ndarray:
        vecteurs = np.zeros((len(textes), self.dimensions), dtype=np.float32)
        for i, texte in enumerate(textes):
            for mot in mots(texte):
                case = int(hashlib.md5(mot.encode()).hexdigest(), 16) % self.dimensions
                vecteurs[i, case] += 1.0
        return normaliser(vecteurs)


def encodeur_depuis(config: dict):
    e = config["embeddings"]
    return EncodeurSentenceTransformers(e["modele"], e["revision"], e.get("taille_lot", 64))


@dataclass
class Vecteurs:
    ids: list[str]
    articles: list[dict]
    matrice: np.ndarray
    calcules: int
    en_cache: int


def articles_de_la_fenetre(conn: psycopg.Connection, debut: datetime, fin: datetime) -> list[dict]:
    """Articles propres publiés dans la fenêtre, dans un ordre stable (pour la reproductibilité)."""
    return conn.execute(
        """
        SELECT id, source, titre, resume, publie_le FROM articles_propres
        WHERE publie_le >= %s AND publie_le < %s ORDER BY id
        """,
        (debut, fin),
    ).fetchall()


def vectoriser(conn: psycopg.Connection, articles: list[dict], encodeur) -> Vecteurs:
    """Vecteurs des articles : lus dans le cache, calculés (et mis en cache) s'ils manquent."""
    ids = [a["id"] for a in articles]
    en_base = {
        r["article_id"]: r["vecteur"]
        for r in conn.execute(
            "SELECT article_id, vecteur FROM embeddings"
            " WHERE modele = %s AND revision = %s AND article_id = ANY(%s)",
            (encodeur.nom, encodeur.revision, ids),
        )
    }
    manquants = [a for a in articles if a["id"] not in en_base]
    if manquants:
        nouveaux = encodeur.encoder([texte_article(a) for a in manquants])
        with conn.transaction():
            for article, vecteur in zip(manquants, nouveaux, strict=True):
                conn.execute(
                    "INSERT INTO embeddings (article_id, modele, revision, vecteur)"
                    " VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (article["id"], encodeur.nom, encodeur.revision, vecteur.tolist()),
                )
                en_base[article["id"]] = vecteur
    dimension = len(next(iter(en_base.values()))) if en_base else 0
    matrice = (
        np.array([en_base[i] for i in ids], dtype=np.float32)
        if ids
        else np.zeros((0, dimension), dtype=np.float32)
    )
    return Vecteurs(
        ids, articles, matrice, calcules=len(manquants), en_cache=len(ids) - len(manquants)
    )
