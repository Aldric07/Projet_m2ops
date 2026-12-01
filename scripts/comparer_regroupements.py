"""Compare trois approches de regroupement sur un vrai jeu d'articles (TD 5, étape 1).

    python scripts/comparer_regroupements.py articles.json > docs/regroupements-comparaison.md

`articles.json` : liste d'articles propres ({id, source, titre, resume, publie_le}), par exemple
exportée de la base. Les trois approches partagent les mêmes vecteurs (config/clustering.yaml) :
1. k-means : il faut lui donner le nombre de groupes k (ici, le k au meilleur score de silhouette) ;
   tout article est forcé dans un groupe ;
2. HDBSCAN : trouve seul le nombre de groupes et laisse les articles isolés dans le bruit ;
3. regroupement hiérarchique agglomératif : fusionne les articles les plus proches jusqu'à un seuil
   de distance ; le nombre de groupes en découle.
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.cluster import AgglomerativeClustering, KMeans
from sklearn.metrics import silhouette_score

from gazette.configuration import charger
from gazette.embeddings import encodeur_depuis, texte_article
from gazette.regroupement import BRUIT, metriques, nommer, regrouper


def kmeans_meilleur_k(matrice: np.ndarray, ks: range) -> tuple[np.ndarray, int]:
    meilleur = (None, None, -1.0)
    for k in ks:
        etiquettes = KMeans(n_clusters=k, n_init=10, random_state=0).fit_predict(matrice)
        score = silhouette_score(matrice, etiquettes, metric="cosine")
        if score > meilleur[2]:
            meilleur = (etiquettes, k, score)
    return meilleur[0], meilleur[1]


def agglomeratif(matrice: np.ndarray, seuil: float, taille_min: int) -> np.ndarray:
    etiquettes = AgglomerativeClustering(
        n_clusters=None, distance_threshold=seuil, metric="cosine", linkage="average"
    ).fit_predict(matrice)
    tailles = Counter(etiquettes.tolist())
    # Les groupes trop petits sont rangés dans le bruit, comme pour HDBSCAN : même lecture.
    return np.array([e if tailles[e] >= taille_min else BRUIT for e in etiquettes])


def decrire(nom: str, explication: str, etiquettes, matrice, articles, duree, nb_mots) -> list[str]:
    m = metriques(matrice, etiquettes)
    textes = [texte_article(a) for a in articles]
    noms = nommer(textes, etiquettes, nb_mots)
    tailles = Counter(e for e in etiquettes.tolist() if e != BRUIT)
    lignes = [
        f"## {nom}",
        "",
        explication,
        "",
        "| Thèmes | Taille médiane | Plus grand | Part de bruit | Silhouette | Durée |",
        "|---:|---:|---:|---:|---:|---:|",
        f"| {m['nb_themes']} | {m['taille_mediane']:.0f} | {m['taille_max']} | "
        f"{m['part_bruit']:.0%} | {m['silhouette']:.2f} | {duree:.1f} s |"
        if m["silhouette"] is not None
        else f"| {m['nb_themes']} | — | — | {m['part_bruit']:.0%} | — | {duree:.1f} s |",
        "",
        "Les cinq plus grands thèmes (mots-clés c-TF-IDF, puis trois titres) :",
        "",
    ]
    for theme, taille in tailles.most_common(5):
        titres = [
            a["titre"] for a, e in zip(articles, etiquettes.tolist(), strict=True) if e == theme
        ]
        lignes.append(f"- **{' · '.join(noms[theme][:4])}** ({taille} articles)")
        lignes += [f"  - {t}" for t in titres[:3]]
    return lignes + [""]


def main(chemin: str) -> None:
    config = charger()
    articles = json.loads(Path(chemin).read_text(encoding="utf-8"))
    encodeur = encodeur_depuis(config)
    t0 = time.monotonic()
    matrice = encodeur.encoder([texte_article(a) for a in articles])
    duree_vecteurs = time.monotonic() - t0
    nb_mots = config["nommage"]["nb_mots_cles"]
    taille_min = config["regroupement"]["min_cluster_size"]

    sortie = [
        "# Trois approches de regroupement, sur les vrais articles",
        "",
        f"{len(articles)} articles propres des dernières 24 h, "
        f"{len({a['source'] for a in articles})} sources. Mêmes vecteurs pour les trois : "
        f"`{encodeur.nom}` (révision `{encodeur.revision[:7]}`), "
        f"calculés en {duree_vecteurs:.1f} s "
        "sur CPU. Silhouette en distance cosinus, hors bruit (de -1 à 1 : plus c'est haut, plus "
        "les groupes sont séparés).",
        "",
    ]

    t0 = time.monotonic()
    etiquettes, k = kmeans_meilleur_k(matrice, range(10, 81, 10))
    sortie += decrire(
        f"1. k-means (k = {k}, choisi au meilleur score de silhouette entre 10 et 80)",
        "Il faut lui donner le nombre de groupes. Tout article est forcé dans un groupe, même "
        "un fait divers isolé : pas de bruit, mais des groupes « fourre-tout ».",
        etiquettes, matrice, articles, time.monotonic() - t0, nb_mots,
    )  # fmt: skip

    t0 = time.monotonic()
    etiquettes, _ = regrouper(matrice, config["regroupement"])
    p = config["regroupement"]
    sortie += decrire(
        f"2. HDBSCAN (min_cluster_size = {p['min_cluster_size']}, "
        f"min_samples = {p['min_samples']})",
        "Il trouve seul le nombre de groupes, et laisse dans le bruit les articles qui ne "
        "ressemblent à aucun autre.",
        etiquettes, matrice, articles, time.monotonic() - t0, nb_mots,
    )  # fmt: skip

    t0 = time.monotonic()
    etiquettes = agglomeratif(matrice, seuil=0.5, taille_min=taille_min)
    sortie += decrire(
        "3. Hiérarchique agglomératif (lien moyen, seuil de distance cosinus 0,5)",
        f"Il fusionne pas à pas les articles les plus proches tant que la distance reste sous le "
        f"seuil. Les groupes de moins de {taille_min} articles sont comptés comme bruit.",
        etiquettes, matrice, articles, time.monotonic() - t0, nb_mots,
    )  # fmt: skip

    print("\n".join(sortie))


if __name__ == "__main__":
    main(sys.argv[1])
