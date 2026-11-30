"""Commande `gazette` : migrations et sources.

  gazette init           migrations + synchronisation de sources.csv
  gazette migrate        applique les migrations en attente
  gazette sources sync   reporte sources.csv dans la table `sources`

L'adresse de la base vient de --database-url ou de la variable DATABASE_URL.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from gazette import db


def _parametres() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gazette", description="La gazette : base et sources.")
    p.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="adresse PostgreSQL (défaut : variable DATABASE_URL)",
    )
    p.add_argument(
        "--sources-csv",
        type=Path,
        default=Path(os.environ.get("GAZETTE_SOURCES_CSV", "sources.csv")),
        help="fichier des sources (défaut : sources.csv)",
    )

    sous = p.add_subparsers(dest="commande", required=True)
    sous.add_parser("init", help="migrations + synchronisation de sources.csv")
    sous.add_parser("migrate", help="applique les migrations en attente")
    sources = sous.add_parser("sources", help="gestion de la table sources")
    actions = sources.add_subparsers(dest="action", required=True)
    actions.add_parser("sync", help="reporte sources.csv dans la table sources")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parametres().parse_args(argv)
    if not args.database_url:
        print("DATABASE_URL manquant", file=sys.stderr)
        return 2

    with db.connecter(args.database_url) as conn:
        if args.commande in ("init", "migrate"):
            print(json.dumps({"migrations_appliquees": db.migrer(conn)}))

        if args.commande == "init" or (args.commande == "sources" and args.action == "sync"):
            sources = db.lire_sources_csv(args.sources_csv)
            db.synchroniser_sources(conn, sources)
            print(json.dumps({"sources_synchronisees": len(sources)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
