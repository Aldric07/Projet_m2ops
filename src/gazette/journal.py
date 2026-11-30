"""Journaux structurés : une ligne JSON par événement, sur la sortie standard.

Exemple :
{"horodatage": "2026-11-30T12:00:00+00:00", "niveau": "INFO", "evenement": "source_collectee",
 "source": "La Croix", "statut": "ok", "recus": 50, "ecrits": 3, "ignores": 47, "duree_ms": 412}
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

logger = logging.getLogger("gazette")


class FormatJson(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ligne = {
            "horodatage": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "niveau": record.levelname,
            "evenement": record.getMessage(),
        }
        ligne.update(getattr(record, "champs", {}))
        if record.exc_info:
            ligne["exception"] = self.formatException(record.exc_info)
        return json.dumps(ligne, ensure_ascii=False, default=str)


def configurer(niveau: int = logging.INFO) -> None:
    """Branche le format JSON sur le logger `gazette` (une seule fois)."""
    if any(isinstance(h.formatter, FormatJson) for h in logger.handlers):
        return
    sortie = logging.StreamHandler(sys.stdout)
    sortie.setFormatter(FormatJson())
    logger.addHandler(sortie)
    logger.setLevel(niveau)
    logger.propagate = False


def evenement(niveau: int, nom: str, **champs) -> None:
    """Journalise un événement avec ses champs : evenement(logging.INFO, "x", source="A")."""
    logger.log(niveau, nom, extra={"champs": champs})
