"""Stockage brut : un fichier JSON par item, sous articles_bruts/<source>/<id>.json.

L'identifiant d'un item dérive de (source, lien) : un item déjà écrit n'est jamais réécrit.
L'écriture passe par un fichier temporaire puis un lien exclusif (`os.link`) : un fichier
présent est toujours complet, même si le programme s'arrête en pleine écriture, et deux
collectes simultanées ne peuvent pas écrire le même item.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path


def slug(nom: str) -> str:
    """Nom de dossier sans accents ni espaces : « Dernières Nouvelles d'Alsace » → dernieres-…"""
    ascii_nom = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_nom.lower()).strip("-")


def chemin_item(base: Path, item: dict) -> Path:
    """Où l'item est (ou sera) écrit : base/<slug de la source>/<id>.json."""
    return base / slug(item["source"]) / f"{item['id']}.json"


def ecrire_items(items: list[dict], base: Path) -> tuple[int, int]:
    """Écrit les items absents. Renvoie (écrits, ignorés car déjà présents)."""
    ecrits = ignores = 0
    for item in items:
        chemin = chemin_item(base, item)
        if chemin.exists():
            ignores += 1
            continue

        chemin.parent.mkdir(parents=True, exist_ok=True)
        fd, temporaire = tempfile.mkstemp(dir=chemin.parent, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(item, f, ensure_ascii=False, indent=2)
            os.link(temporaire, chemin)  # échoue si le fichier existe déjà : pas de doublon
            ecrits += 1
        except FileExistsError:
            ignores += 1  # écrit entre-temps (même item deux fois, ou collecte simultanée)
        finally:
            os.unlink(temporaire)
    return ecrits, ignores
