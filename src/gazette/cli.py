"""Commande `gazette` : base, sources et collecte.

  gazette init                          migrations + synchronisation de sources.csv
  gazette migrate                       applique les migrations en attente
  gazette sources sync                  reporte sources.csv dans la table `sources`
  gazette sources etat                  état de chaque source (réussite, échecs, sommeil, erreur)
  gazette sources reactiver NOM         réveille une source mise en sommeil
  gazette collecter [--source NOM ...]  collecte les sources actives (ou seulement NOM) ;
                                        code de sortie 1 si une source vient d'être mise en sommeil
                                        ou si la machine n'a pas de réseau
  gazette nettoyer                      items bruts → articles_propres / rejets, métriques,
                                        rapport de qualité du jour (rapports/qualite-YYYY-MM-DD.md)
  gazette controler                     faits vérifiés sur les données, métriques, alerte webhook ;
                                        code de sortie 1 si un fait est faux
  gazette regrouper                     thèmes des dernières 24 h (embeddings, HDBSCAN, c-TF-IDF),
                                        run tracé dans la table runs et dans MLflow

L'adresse de la base vient de --database-url ou de la variable DATABASE_URL ;
le dossier des items bruts de --articles-bruts ou de ARTICLES_BRUTS (défaut : articles_bruts),
celui des rapports de --rapports ou de RAPPORTS (défaut : rapports).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from gazette import db, journal
from gazette.collecteur import collecter_tout
from gazette.controles import controler, metriques_nettoyage, publier_metriques
from gazette.nettoyage import nettoyer
from gazette.rapport import ecrire_rapport

PARIS = ZoneInfo("Europe/Paris")  # affichage seulement : la base reste en UTC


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
    p.add_argument(
        "--rapports",
        type=Path,
        default=Path(os.environ.get("RAPPORTS", "rapports")),
        help="dossier des rapports de qualité (défaut : variable RAPPORTS, sinon rapports)",
    )

    sous = p.add_subparsers(dest="commande", required=True)
    sous.add_parser("init", help="migrations + synchronisation de sources.csv")
    sous.add_parser("migrate", help="applique les migrations en attente")
    sources = sous.add_parser("sources", help="gestion de la table sources")
    actions = sources.add_subparsers(dest="action", required=True)
    actions.add_parser("sync", help="reporte sources.csv dans la table sources")
    actions.add_parser("etat", help="état de chaque source")
    reactiver = actions.add_parser("reactiver", help="réveille une source mise en sommeil")
    reactiver.add_argument("nom", help="nom de la source, tel que dans sources.csv")
    collecter = sous.add_parser("collecter", help="collecte les sources actives")
    collecter.add_argument(
        "--source",
        action="append",
        dest="sources",
        metavar="NOM",
        help="ne collecter que cette source (option répétable)",
    )
    sous.add_parser("nettoyer", help="nettoie les nouveaux items bruts et écrit le rapport")
    sous.add_parser("controler", help="contrôles de qualité, métriques et alerte")
    sous.add_parser("regrouper", help="thèmes des dernières 24 h, run tracé")
    return p


def _date(valeur: datetime | None) -> str:
    """Date lisible, en heure de Paris (la base stocke tout en UTC)."""
    if not valeur:
        return "jamais"
    return valeur.astimezone(PARIS).strftime("%Y-%m-%d %H:%M")


def _afficher_etat(lignes: list[dict]) -> None:
    """Tableau lisible. État : actif, sommeil (3 échecs) ou inactif (collecte = non)."""
    print(
        f"{'source':<30} {'type':<4} {'état':<8} {'échecs':>6} {'articles':>8} {'sommeils':>8}"
        "  dernière réussite (Paris)"
    )
    for r in lignes:
        if r["actif"]:
            etat = "actif"
        elif r["en_sommeil_depuis"]:
            etat = "sommeil"
        else:
            etat = "inactif"
        print(
            f"{r['nom']:<30} {r['type']:<4} {etat:<8} {r['echecs_consecutifs']:>6} "
            f"{r['articles_ecrits']:>8} {r['mises_en_sommeil']:>8}  {_date(r['derniere_reussite'])}"
        )
        if r["en_sommeil_depuis"]:
            print(f"{'':<30} └ en sommeil depuis {_date(r['en_sommeil_depuis'])}")
        if r["derniere_erreur"]:
            print(f"{'':<30} └ {r['derniere_erreur']}")


def _regrouper(conn) -> int:
    """Un run de regroupement, avec la configuration de config/clustering.yaml."""
    from gazette import configuration
    from gazette.embeddings import encodeur_depuis
    from gazette.themes import SuiviMLflow, lancer_run

    config = configuration.charger()
    uri = os.environ.get("MLFLOW_TRACKING_URI")
    suivi = SuiviMLflow(uri) if uri else None
    if suivi is None:
        print("MLFLOW_TRACKING_URI non défini : run tracé dans la table runs seulement",
              file=sys.stderr)  # fmt: skip
    resume = lancer_run(conn, config, encodeur_depuis(config), suivi)
    print(json.dumps(resume, ensure_ascii=False, default=str))
    return 0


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

        elif args.commande == "sources" and args.action == "reactiver":
            if not db.reactiver_source(conn, args.nom):
                print(f"source inconnue : {args.nom}", file=sys.stderr)
                return 1
            print(json.dumps({"reactivee": args.nom}, ensure_ascii=False))

        elif args.commande == "collecter":
            journal.configurer()
            compteurs = collecter_tout(conn, args.articles_bruts, args.sources)
            if compteurs["hors_ligne"]:
                # La machine n'a pas de réseau : aucune source n'est mise en cause, mais la
                # tâche doit finir en erreur pour qu'on voie que rien n'a été collecté.
                print(
                    "pas de réseau sur cette machine : passage arrêté, aucun échec compté "
                    f"aux sources ({len(compteurs['non_collectees'])} non collectée(s))",
                    file=sys.stderr,
                )
                return 1
            if compteurs["mises_en_sommeil"]:
                # Code de sortie 1 : Airflow (ou un script) voit l'échec, quelqu'un regarde.
                endormies = ", ".join(compteurs["mises_en_sommeil"])
                print(
                    f"source(s) mise(s) en sommeil : {endormies}. "
                    "Après correction : gazette sources reactiver NOM",
                    file=sys.stderr,
                )
                return 1

        elif args.commande == "nettoyer":
            journal.configurer()
            compteurs = nettoyer(conn, args.articles_bruts)
            publier_metriques(conn, datetime.now(UTC), metriques_nettoyage(compteurs))
            chemin, _ = ecrire_rapport(conn, args.rapports, dernier_passage=compteurs)
            print(json.dumps({"rapport": str(chemin)}, ensure_ascii=False))

        elif args.commande == "controler":
            journal.configurer()
            resultat = controler(conn)
            if resultat["faux"]:
                # Code de sortie 1 : la tâche Airflow passe au rouge tant qu'un fait est faux.
                print(f"contrôle(s) en échec : {', '.join(resultat['faux'])}", file=sys.stderr)
                return 1

        elif args.commande == "regrouper":
            journal.configurer()
            return _regrouper(conn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
