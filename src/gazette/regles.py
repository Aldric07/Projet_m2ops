"""Règles d'exclusion (TD 4) : chargées depuis regles.toml, évaluées dans l'ordre du fichier.

- `Regles.evaluer(item)` applique les règles sur un item normalisé, sauf les doublons, et
  renvoie le premier `Rejet` (identifiant de la règle + détail), ou None si l'item est gardé.
- `Dedoublonneur` repère les doublons exacts et approximatifs par rapport aux articles déjà
  gardés : il a une mémoire, il est donc séparé des règles sans état.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

from gazette.normalisation import mots, titre_normalise


@dataclass(frozen=True)
class Rejet:
    regle: str
    detail: str


@dataclass(frozen=True)
class Regle:
    id: str
    type: str
    description: str
    raison: str
    exemple: str
    champs: tuple[str, ...] = ()
    motifs: tuple[re.Pattern, ...] = ()
    rubriques: frozenset[str] = frozenset()


def _lire_toml(chemin: Path | None) -> dict:
    if chemin is not None:
        return tomllib.loads(chemin.read_text(encoding="utf-8"))
    return tomllib.loads((resources.files("gazette") / "regles.toml").read_text(encoding="utf-8"))


def _rubriques_de(item: dict) -> set[str]:
    """Segments du chemin du lien et catégories de l'item, en minuscules."""
    segments = {s.lower() for s in urlsplit(item.get("lien", "")).path.split("/") if s}
    categories = (item.get("payload") or {}).get("categories") or []
    return segments | {c.lower() for c in categories}


class Regles:
    def __init__(self, chemin: Path | None = None) -> None:
        config = _lire_toml(chemin)
        self.parametres: dict = config["parametres"]
        self.controles: dict = config.get("controles", {})
        self.liste: list[Regle] = [
            Regle(
                id=r["id"],
                type=r["type"],
                description=r["description"],
                raison=r["raison"],
                exemple=r["exemple"],
                champs=tuple(r.get("champs", ())),
                motifs=tuple(re.compile(m, re.IGNORECASE) for m in r.get("motifs", ())),
                rubriques=frozenset(x.lower() for x in r.get("rubriques", ())),
            )
            for r in config["regle"]
        ]

    def ids(self) -> list[str]:
        return [r.id for r in self.liste]

    def evaluer(self, item: dict) -> Rejet | None:
        """Première règle (hors doublons) qui écarte l'item normalisé, ou None s'il est gardé."""
        for regle in self.liste:
            rejet = self._appliquer(regle, item)
            if rejet:
                return rejet
        return None

    def _appliquer(self, regle: Regle, item: dict) -> Rejet | None:
        p = self.parametres
        publie, recupere = item.get("publie_le"), item.get("recupere_le")

        if regle.type == "motifs":
            for champ in regle.champs:
                for motif in regle.motifs:
                    trouve = motif.search(item.get(champ) or "")
                    if trouve:
                        return Rejet(regle.id, f"{champ} contient « {trouve.group(0)} »")
            return None

        if regle.type == "rubriques":
            communes = _rubriques_de(item) & regle.rubriques
            return Rejet(regle.id, f"rubrique {sorted(communes)[0]}") if communes else None

        # Règles « code »
        if regle.id == "R01_titre_vide":
            titre = item.get("titre") or ""
            marqueur = next((m for m in p["marqueurs_gabarit"] if m in titre), None)
            if marqueur:
                return Rejet(regle.id, f"reste de gabarit « {marqueur} »")
            if len(titre) < p["titre_longueur_min"]:
                return Rejet(regle.id, f"titre de {len(titre)} caractères")
        elif regle.id == "R02_date_future" and publie and recupere:
            avance = publie - recupere
            if avance > timedelta(minutes=p["tolerance_futur_minutes"]):
                return Rejet(regle.id, f"publié {_duree(avance)} après la collecte")
        elif regle.id == "R03_sans_date" and publie is None:
            return Rejet(regle.id, "aucune date de publication")
        elif regle.id == "R04_trop_vieux" and publie and recupere:
            age = recupere - publie
            if age > timedelta(hours=p["fraicheur_heures"]):
                return Rejet(regle.id, f"publié {_duree(age)} avant la collecte")
        return None


def _duree(ecart: timedelta) -> str:
    heures = ecart.total_seconds() / 3600
    return f"{heures / 24:.0f} j" if heures >= 48 else f"{heures:.0f} h"


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    """Indice de Jaccard : mots en commun / mots au total (1 = identiques, 0 = rien en commun)."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass
class _Garde:
    id: str
    source: str
    titre: str
    mots: frozenset[str]
    publie_le: datetime | None


class Dedoublonneur:
    """Mémoire des articles gardés, pour repérer les doublons exacts et approximatifs."""

    def __init__(self, parametres: dict) -> None:
        self.seuil = parametres["seuil_jaccard"]
        self.mots_min = parametres["mots_min_doublon_proche"]
        self.fenetre = timedelta(hours=parametres["fenetre_doublon_heures"])
        self._exacts: dict[str, _Garde] = {}
        self._gardes: list[_Garde] = []

    def verifier(self, item: dict) -> Rejet | None:
        cle = titre_normalise(item["titre"])
        if cle in self._exacts:
            g = self._exacts[cle]
            return Rejet("R13_doublon_exact", f"même titre que {g.source} ({g.id})")
        ensemble = mots(item["titre"])
        if len(ensemble) < self.mots_min:
            return None
        for g in self._gardes:
            if (
                item.get("publie_le")
                and g.publie_le
                and abs(item["publie_le"] - g.publie_le) > self.fenetre
            ):
                continue
            score = jaccard(ensemble, g.mots)
            if score >= self.seuil:
                return Rejet(
                    "R14_doublon_proche", f"{score:.0%} de mots communs avec {g.source} ({g.id})"
                )
        return None

    def garder(self, item: dict) -> None:
        garde = _Garde(
            id=item["id"],
            source=item["source"],
            titre=item["titre"],
            mots=mots(item["titre"]),
            publie_le=item.get("publie_le"),
        )
        self._exacts.setdefault(titre_normalise(item["titre"]), garde)
        self._gardes.append(garde)
