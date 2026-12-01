"""Lecture de config/clustering.yaml, le fichier des paramètres du regroupement (TD 5)."""

from __future__ import annotations

import os
from pathlib import Path

import yaml

CHEMIN_PAR_DEFAUT = Path("config/clustering.yaml")


def chemin_configuration() -> Path:
    """Chemin du fichier : variable GAZETTE_CONFIG_CLUSTERING, sinon config/clustering.yaml."""
    return Path(os.environ.get("GAZETTE_CONFIG_CLUSTERING", CHEMIN_PAR_DEFAUT))


def charger(chemin: Path | None = None) -> dict:
    """Charge et vérifie la configuration. Lève ValueError si une section manque."""
    chemin = chemin or chemin_configuration()
    config = yaml.safe_load(chemin.read_text(encoding="utf-8"))
    manquantes = {"fenetre_heures", "embeddings", "regroupement", "nommage"} - set(config or {})
    if manquantes:
        raise ValueError(f"{chemin} : sections manquantes {sorted(manquantes)}")
    return config
