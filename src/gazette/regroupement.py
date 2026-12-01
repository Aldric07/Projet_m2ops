"""Regroupement par thèmes et nommage (TD 5).

- `regrouper` : HDBSCAN sur les vecteurs normalisés. Il trouve seul le nombre de thèmes et
  laisse les articles isolés dans le bruit (étiquette -1) au lieu de les forcer dans un thème.
- `nommer` : c-TF-IDF (TF-IDF « par classe ») : les mots fréquents dans un thème et rares
  dans les autres ; le nom du thème = ses premiers mots-clés.
- `metriques` : nombre de thèmes, taille médiane, part de bruit, silhouette.
Tous les paramètres viennent de config/clustering.yaml.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

import numpy as np
from sklearn.cluster import HDBSCAN
from sklearn.metrics import silhouette_score

BRUIT = -1

# Mots vides du français (et restes fréquents des titres de presse), sans accents : on compare
# des mots normalisés. Ils n'apportent rien au nom d'un thème.
MOTS_VIDES = frozenset(
    """
    a ai aie aient aies ait as au aucun aucune aupres aussi autre autres aux avait avaient avec
    avez avoir avons ayant c ca car ce ceci cela celle celles celui cependant ces cet cette ceux
    chez ci comme comment contre d dans de des deja depuis donc dont du elle elles en encore
    entre est et etaient etait ete etre eu eux fait faire fois font hors il ils j je jusqu jusque
    l la le les leur leurs lui m ma mais me meme memes mes moi moins mon n ne ni non nos notre
    nous on ont ou par parce pas peu peut plus pour pourquoi qu quand que quel quelle quelles
    quels qui quoi s sa sans se selon ses si sinon soit son sont sous sur t ta te tes toi ton
    tous tout toute toutes tres tu un une unes uns va vers voici voila vos votre vous y
    apres avant ans an deux trois quatre cinq six sept huit neuf dix premier premiere nouveau
    nouvelle nouveaux selon alors ainsi tandis lors entre faut veut doit peuvent etre ete
    lundi mardi mercredi jeudi vendredi samedi dimanche janvier fevrier mars avril mai juin
    juillet aout septembre octobre novembre decembre hier aujourd aujourdhui demain soir matin
    direct video photos images que qu ce quoi dont ou
    """.split()
)
_MOT = re.compile(r"[a-z0-9][a-z0-9-]*[a-z0-9]|[a-z]")


def regrouper(matrice: np.ndarray, parametres: dict) -> tuple[np.ndarray, np.ndarray]:
    """Étiquette de thème de chaque vecteur (-1 = bruit) et force du rattachement (0 à 1)."""
    if len(matrice) < parametres["min_cluster_size"]:
        return np.full(len(matrice), BRUIT), np.zeros(len(matrice))
    modele = HDBSCAN(
        min_cluster_size=parametres["min_cluster_size"],
        min_samples=parametres.get("min_samples"),
        metric=parametres.get("metric", "euclidean"),
        cluster_selection_method=parametres.get("cluster_selection_method", "eom"),
        copy=True,
    ).fit(matrice)
    return modele.labels_, modele.probabilities_


def jetons(texte: str) -> list[str]:
    """Mots d'un texte : minuscules, sans accents, sans mots vides ni nombres seuls.

    Les apostrophes deviennent des espaces AVANT de retirer les accents : sinon l'apostrophe
    typographique « ’ » disparaît et colle les mots (« l’Alaska » → « lalaska », « d’assises »
    → « dassises », constaté sur les thèmes du 30/11).
    """
    texte = re.sub(r"['’`´]", " ", texte.lower())
    sans_accents = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    return [
        m
        for m in _MOT.findall(sans_accents)
        if m not in MOTS_VIDES and not m.isdigit() and len(m) > 2
    ]


def nommer(textes: list[str], etiquettes: np.ndarray, nb_mots: int) -> dict[int, list[str]]:
    """Mots-clés de chaque thème par c-TF-IDF.

    Chaque thème est vu comme un seul document (la somme de ses textes). Score d'un mot dans
    un thème : sa fréquence dans le thème × log(1 + taille moyenne d'un thème / sa fréquence
    totale). Un mot présent partout (« france », « gouvernement ») pèse donc peu.
    """
    themes = sorted(set(etiquettes.tolist()) - {BRUIT})
    if not themes:
        return {}
    comptes = {t: Counter() for t in themes}
    for texte, t in zip(textes, etiquettes.tolist(), strict=True):
        if t != BRUIT:
            comptes[t].update(jetons(texte))
    total = Counter()
    for c in comptes.values():
        total.update(c)
    moyenne = sum(sum(c.values()) for c in comptes.values()) / len(themes)
    noms = {}
    for t, c in comptes.items():
        taille = sum(c.values()) or 1
        scores = {mot: (n / taille) * np.log(1 + moyenne / total[mot]) for mot, n in c.items()}
        noms[t] = [m for m, _ in sorted(scores.items(), key=lambda x: (-x[1], x[0]))[:nb_mots]]
    return noms


def metriques(matrice: np.ndarray, etiquettes: np.ndarray) -> dict:
    """Nombre de thèmes, taille médiane, part de bruit, silhouette (hors bruit, en cosinus)."""
    n = len(etiquettes)
    tailles = Counter(t for t in etiquettes.tolist() if t != BRUIT)
    dans_un_theme = etiquettes != BRUIT
    silhouette = None
    if len(tailles) >= 2 and dans_un_theme.sum() > len(tailles):
        silhouette = float(
            silhouette_score(matrice[dans_un_theme], etiquettes[dans_un_theme], metric="cosine")
        )
    return {
        "nb_articles": n,
        "nb_themes": len(tailles),
        "taille_mediane": float(np.median(list(tailles.values()))) if tailles else 0.0,
        "taille_max": max(tailles.values()) if tailles else 0,
        "part_bruit": float((~dans_un_theme).sum() / n) if n else 0.0,
        "silhouette": silhouette,
    }
