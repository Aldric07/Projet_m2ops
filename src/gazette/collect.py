"""Collecte d'une source : lire son flux et écrire ses items bruts dans articles_bruts/.

Le format des items est défini dans `gazette.flux`, leur écriture sans doublon dans
`gazette.stockage`. Ce module sera remplacé par le collecteur multi-sources (TD 3, étape 4).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from gazette.flux import lire_flux
from gazette.stockage import ecrire_items

USER_AGENT = "LaGazetteBot/0.1 (projet etudiant M2Ops)"
TIMEOUT_S = 20


def load_source_url(name: str, sources_csv: Path) -> str:
    """Retrouve l'adresse du flux d'une source dans sources.csv (colonne `acces`)."""
    with sources_csv.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if row["nom"].strip().casefold() == name.strip().casefold():
                return row["acces"].split()[0]
    raise KeyError(f"source inconnue dans {sources_csv}: {name}")


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return response.read()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collecte une source de sources.csv.")
    parser.add_argument("--source", default="La Croix", help="nom de la source (colonne `nom`)")
    parser.add_argument("--sources-csv", type=Path, default=Path("sources.csv"))
    parser.add_argument("--out-dir", type=Path, default=Path("articles_bruts"))
    args = parser.parse_args(argv)

    recupere_le = datetime.now(UTC)
    url = load_source_url(args.source, args.sources_csv)
    items = lire_flux(fetch(url), args.source, recupere_le)
    ecrits, ignores = ecrire_items(items, args.out_dir)
    print(
        json.dumps(
            {"source": args.source, "recus": len(items), "ecrits": ecrits, "ignores": ignores},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
