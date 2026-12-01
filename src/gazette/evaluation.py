"""Évaluation automatique d'un run de regroupement (TD 6).

Sans vérité terrain, on juge un run sur ses métriques internes, avec les seuils de
config/evaluation.yaml :
- **seuils durs** (pas de thème géant, pas 80 % de bruit…) : un seul franchi, le run est
  « recalé » et ne publie pas ses thèmes ;
- **dérive** : un seuil plus serré franchi plusieurs jours de suite (comparaison avec les
  runs des jours précédents) donne le verdict « revue » : thèmes publiés, mais à regarder ;
- sinon le run est « accepté ».
Le verdict et ses raisons sont enregistrés sur le run (table `runs`, et tag MLflow).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import yaml

CHEMIN_PAR_DEFAUT = Path("config/evaluation.yaml")
PARIS = ZoneInfo("Europe/Paris")  # un « jour » de la presse, c'est un jour à Paris

ACCEPTE, REVUE, RECALE = "accepte", "revue", "recale"


def charger(chemin: Path | None = None) -> dict:
    """Charge config/evaluation.yaml (ou GAZETTE_CONFIG_EVALUATION)."""
    chemin = chemin or Path(os.environ.get("GAZETTE_CONFIG_EVALUATION", CHEMIN_PAR_DEFAUT))
    config = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
    manquantes = {"seuils", "derive", "relecture"} - set(config)
    if manquantes:
        raise ValueError(f"{chemin} : sections manquantes {sorted(manquantes)}")
    return config


@dataclass
class Verdict:
    verdict: str
    raisons: list[str] = field(default_factory=list)

    @property
    def publie(self) -> bool:
        return self.verdict != RECALE


def part_plus_gros_theme(mesures: dict) -> float:
    n = mesures.get("nb_articles") or 0
    return (mesures.get("taille_max") or 0) / n if n else 0.0


def _franchis(mesures: dict, seuils: dict) -> list[str]:
    """Les seuils franchis par ces métriques, en phrases lisibles. Clés absentes : ignorées."""
    raisons = []
    silhouette = mesures.get("silhouette")
    verifs = [
        ("nb_articles_min", mesures.get("nb_articles", 0), "articles", "<"),
        ("nb_themes_min", mesures.get("nb_themes", 0), "thèmes", "<"),
        ("part_bruit_max", mesures.get("part_bruit", 0.0), "part de bruit", ">"),
        ("part_plus_gros_theme_max", part_plus_gros_theme(mesures), "plus gros thème", ">"),
    ]
    for cle, valeur, libelle, sens in verifs:
        if cle not in seuils:
            continue
        seuil = seuils[cle]
        if (sens == "<" and valeur < seuil) or (sens == ">" and valeur > seuil):
            mot = "sous le minimum" if sens == "<" else "au-dessus du maximum"
            raisons.append(f"{libelle} {_format(valeur)} {mot} {_format(seuil)} ({cle})")
    if "silhouette_min" in seuils:
        if silhouette is None:
            raisons.append("silhouette incalculable (moins de deux thèmes) (silhouette_min)")
        elif silhouette < seuils["silhouette_min"]:
            raisons.append(
                f"silhouette {_format(silhouette)} sous le minimum "
                f"{_format(seuils['silhouette_min'])} (silhouette_min)"
            )
    return raisons


def _format(x) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") if isinstance(x, float) else str(x)


def _cles(raisons: list[str]) -> set[str]:
    """« … (part_bruit_max) » → part_bruit_max : le seuil en cause, pour comparer les jours."""
    return {r.rsplit("(", 1)[-1].rstrip(")") for r in raisons}


def jour_paris(instant: datetime):
    return instant.astimezone(PARIS).date()


def metriques_des_jours_precedents(
    conn: psycopg.Connection, maintenant: datetime, nb_jours: int, sauf_run: str | None = None
) -> dict:
    """Pour chacun des `nb_jours` jours (à Paris) avant celui de `maintenant` : les métriques
    du dernier run réussi de ce jour. Un jour sans run réussi est absent du résultat."""
    aujourd_hui = jour_paris(maintenant)
    jours = [aujourd_hui - timedelta(days=i) for i in range(1, nb_jours + 1)]
    lignes = conn.execute(
        """
        SELECT DISTINCT ON (jour) jour, metriques FROM (
            SELECT (debut AT TIME ZONE 'Europe/Paris')::date AS jour, debut, metriques
            FROM runs
            WHERE statut = 'reussi' AND run_id IS DISTINCT FROM %s
        ) r
        WHERE jour = ANY(%s)
        ORDER BY jour, debut DESC
        """,
        (sauf_run, jours),
    ).fetchall()
    return {ligne["jour"]: ligne["metriques"] for ligne in lignes}


def evaluer(
    conn: psycopg.Connection | None,
    mesures: dict,
    config: dict,
    maintenant: datetime,
    run_id: str | None = None,
) -> Verdict:
    """Le verdict d'un run. Sans connexion (CI), la dérive n'est pas vérifiée."""
    raisons = _franchis(mesures, config["seuils"])
    if raisons:
        return Verdict(RECALE, raisons)

    derive = config["derive"]
    seuils_derive = {k: v for k, v in derive.items() if k != "jours_consecutifs"}
    aujourd_hui = _franchis(mesures, seuils_derive)
    jours = int(derive.get("jours_consecutifs", 2))
    if not aujourd_hui or conn is None or jours < 2:
        return Verdict(ACCEPTE, [])

    precedents = metriques_des_jours_precedents(conn, maintenant, jours - 1, run_id)
    persistants = _cles(aujourd_hui)
    for i in range(1, jours):
        jour = jour_paris(maintenant) - timedelta(days=i)
        if jour not in precedents:
            return Verdict(ACCEPTE, [])  # pas de run ce jour-là : la série est rompue
        persistants &= _cles(_franchis(precedents[jour], seuils_derive))
    if not persistants:
        return Verdict(ACCEPTE, [])
    return Verdict(
        REVUE,
        [f"dérive {jours} jours de suite : {r}" for r in aujourd_hui if _cles([r]) & persistants],
    )
