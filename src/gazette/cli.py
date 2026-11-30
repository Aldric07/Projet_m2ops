"""Commande `gazette` : base, sources et collecte.

  gazette init                          migrations + synchronisation de sources.csv
  gazette migrate                       applique les migrations en attente
  gazette sources sync                  reporte sources.csv dans la table `sources`
  gazette sources etat                  état de chaque source (réussite, échecs, erreur)
  gazette collecter [--source NOM ...]  collecte les sources actives (ou seulement NOM)

L'adresse de la base vient de --database-url ou de la variable DATABASE_URL ;
le dossier des items bruts de --articles-bruts ou de ARTICLES_BRUTS (défaut : articles_bruts).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from gazette import db, journal
from gazette.collecteur import collecter_tout


def _parametres() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gazette", description="La gazette : base, sources, collecte.")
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
    p.add_argument(
        "--articles-bruts",
        type=Path,
        default=Path(os.environ.get("ARTICLES_BRUTS", "articles_bruts")),
        help="dossier des items bruts (défaut : variable ARTICLES_BRUTS, sinon articles_bruts)",
    )

    sous = p.add_subparsers(dest="commande", required=True)
    sous.add_parser("init", help="migrations + synchronisation de sources.csv")
    sous.add_parser("migrate", help="applique les migrations en attente")
    sources = sous.add_parser("sources", help="gestion de la table sources")
    actions = sources.add_subparsers(dest="action", required=True)
    actions.add_parser("sync", help="reporte sources.csv dans la table sources")
    actions.add_parser("etat", help="état de chaque source")
    collecter = sous.add_parser("collecter", help="collecte les sources actives")
    collecter.add_argument(
        "--source",
        action="append",
        dest="sources",
        metavar="NOM",
        help="ne collecter que cette source (option répétable)",
    )
    return p


def _afficher_etat(lignes: list[dict]) -> None:
    print(
        f"{'source':<30} {'type':<4} {'actif':<5} {'échecs':>6} {'articles':>8}  dernière réussite"
    )
    for r in lignes:
        reussite = (
            r["derniere_reussite"].strftime("%Y-%m-%d %H:%M")
            if r["derniere_reussite"]
            else "jamais"
        )
        print(
            f"{r['nom']:<30} {r['type']:<4} {'oui' if r['actif'] else 'non':<5} "
            f"{r['echecs_consecutifs']:>6} {r['articles_ecrits']:>8}  {reussite}"
        )
        if r["derniere_erreur"]:
            print(f"{'':<30} └ {r['derniere_erreur']}")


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

        elif args.commande == "sources" and args.action == "etat":
            _afficher_etat(db.etat_sources(conn))

        elif args.commande == "collecter":
            journal.configurer()
            collecter_tout(conn, args.articles_bruts, args.sources)
    return 0


if __name__ == "__main__":
    sys.exit(main())
