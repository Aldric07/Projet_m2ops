"""Le jeu de référence de la CI (TD 6) : les données d'hier, figées dans le dépôt.

La CI GitHub n'a pas accès à notre base. Pour qu'une PR qui change les paramètres soit
évaluée « sur les données d'hier », on exporte dans data/evaluation/reference.json.gz les
articles du dernier run publié : identifiant, source, titre et **vecteur** (déjà calculé,
pour que la CI n'ait pas à télécharger le modèle). Pas les extraits : le dépôt est public,
on ne republie pas le contenu des journaux.

- `exporter` (sur la machine du pipeline) : écrit le fichier ;
- `evaluer_reference` (en CI, sans base) : regroupe ces vecteurs avec les paramètres de la PR
  et applique les seuils durs de config/evaluation.yaml.
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import psycopg

from gazette.embeddings import articles_de_la_fenetre, vectoriser
from gazette.evaluation import evaluer, part_plus_gros_theme
from gazette.regroupement import BRUIT, metriques, nommer, regrouper
from gazette.themes import empreinte_entree

CHEMIN_PAR_DEFAUT = Path("data/evaluation/reference.json.gz")


def exporter(
    conn: psycopg.Connection,
    encodeur,
    sortie: Path = CHEMIN_PAR_DEFAUT,
    run_id: str | None = None,
) -> dict:
    """Exporte les articles du run `run_id` (défaut : le dernier publié), avec leurs vecteurs
    pour le modèle de `encodeur` (lus dans le cache, calculés s'ils manquent)."""
    if run_id is None:
        ligne = conn.execute(
            "SELECT run_id FROM runs WHERE statut = 'reussi' AND verdict IN ('accepte', 'revue')"
            " ORDER BY debut DESC LIMIT 1"
        ).fetchone()
        if ligne is None:
            raise ValueError("aucun run publié à exporter")
        run_id = ligne["run_id"]
    run = conn.execute("SELECT * FROM runs WHERE run_id = %s", (run_id,)).fetchone()
    articles = articles_de_la_fenetre(conn, run["fenetre_debut"], run["fenetre_fin"])
    vecteurs = vectoriser(conn, articles, encodeur)
    contenu = {
        "cree_le": datetime.now(UTC).isoformat(timespec="seconds"),
        "run_id": run_id,
        "hash_entree": empreinte_entree(articles),
        "fenetre": [run["fenetre_debut"].isoformat(), run["fenetre_fin"].isoformat()],
        "modele": encodeur.nom,
        "revision": encodeur.revision,
        "articles": [{"id": a["id"], "source": a["source"], "titre": a["titre"]} for a in articles],
        # 5 décimales : largement assez pour HDBSCAN, et un fichier deux fois plus léger.
        "vecteurs": np.round(vecteurs.matrice.astype(float), 5).tolist(),
    }
    sortie.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(sortie, "wt", encoding="utf-8") as f:
        json.dump(contenu, f, ensure_ascii=False, separators=(",", ":"))
    return {k: contenu[k] for k in ("cree_le", "run_id", "hash_entree", "modele", "revision")} | {
        "nb_articles": len(articles),
        "fichier": str(sortie),
    }


def charger(chemin: Path = CHEMIN_PAR_DEFAUT) -> dict:
    with gzip.open(chemin, "rt", encoding="utf-8") as f:
        return json.load(f)


class ModeleDifferent(Exception):
    """Les vecteurs de référence viennent d'un autre modèle que celui de la configuration."""


def evaluer_reference(
    reference: dict,
    config: dict,
    config_evaluation: dict,
    maintenant: datetime | None = None,
) -> dict:
    """Regroupe les vecteurs de référence avec `config` et applique les seuils durs.

    La dérive n'est pas vérifiée ici (elle compare plusieurs jours, en base) : c'est le
    pipeline qui le fait à chaque run.
    """
    e = config["embeddings"]
    if (e["modele"], e["revision"]) != (reference["modele"], reference["revision"]):
        raise ModeleDifferent(
            f"la configuration utilise {e['modele']}@{e['revision'][:8]}, la référence "
            f"{reference['modele']}@{reference['revision'][:8]} : régénérer la référence avec "
            "le nouveau modèle (`gazette reference exporter`, cf. docs/mlops.md)"
        )
    maintenant = maintenant or datetime.now(UTC)
    matrice = np.asarray(reference["vecteurs"], dtype=np.float32)
    etiquettes, _ = regrouper(matrice, config["regroupement"])
    mesures = metriques(matrice, etiquettes)
    mesures["part_plus_gros_theme"] = round(part_plus_gros_theme(mesures), 4)
    titres = [a["titre"] for a in reference["articles"]]
    noms = nommer(titres, etiquettes, config["nommage"]["nb_mots_cles"])
    tailles = Counter(t for t in etiquettes.tolist() if t != BRUIT)
    plus_gros = [
        {"nom": " · ".join(noms[t][: config["nommage"]["nb_mots_nom"]]), "taille": n}
        for t, n in tailles.most_common(10)
    ]
    verdict = evaluer(None, mesures, config_evaluation, maintenant)
    age = (maintenant - datetime.fromisoformat(reference["cree_le"])).total_seconds() / 86400
    return {
        "reference": {
            "run_id": reference["run_id"],
            "cree_le": reference["cree_le"],
            "age_jours": round(age, 1),
            "nb_articles": len(titres),
        },
        "metriques": mesures,
        "verdict": verdict.verdict,
        "raisons": verdict.raisons,
        "themes": plus_gros,
    }
