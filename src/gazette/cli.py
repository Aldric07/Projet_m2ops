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
                                        avec la version en service du registre ; run tracé
  gazette evaluer [--run RUN]           verdict du dernier run (seuils, dérive) : thèmes publiés
                                        ou retirés, candidate promue ou recalée ; code 3 si recalé
  gazette evaluer --reference FICHIER   en CI, sans base : les paramètres de config/clustering.yaml
                                        sur les données de référence ; code 3 si recalé
  gazette modele etat                   registre des versions et dernières promotions
  gazette modele en-service             la version qui tourne et ses paramètres (JSON)
  gazette modele promouvoir V --par QUI met la version V en service (tracé)
  gazette modele retour-arriere --par QUI  remet en service la version d'avant (tracé)
  gazette relire --par QUI              relecture humaine d'un échantillon du run du jour
  gazette reference exporter            fige les données du dernier run publié pour la CI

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

    evaluer = sous.add_parser("evaluer", help="évalue le dernier run (ou la référence, en CI)")
    evaluer.add_argument("--run", help="run à évaluer (défaut : le dernier pas encore évalué)")
    evaluer.add_argument(
        "--reference", type=Path, help="sans base : évaluer ces données de référence (CI)"
    )

    modele = sous.add_parser("modele", help="registre des versions du modèle")
    actions_modele = modele.add_subparsers(dest="action", required=True)
    actions_modele.add_parser("etat", help="les versions et les dernières promotions")
    actions_modele.add_parser("en-service", help="la version en service (JSON)")
    promouvoir = actions_modele.add_parser("promouvoir", help="met une version en service")
    promouvoir.add_argument("version", help="ex. v2")
    retour = actions_modele.add_parser("retour-arriere", help="revient à la version d'avant")
    for a in (promouvoir, retour):
        a.add_argument("--par", required=True, help="qui décide (prénom), gardé dans le registre")
        a.add_argument("--motif", help="pourquoi, gardé dans le registre")

    relire = sous.add_parser("relire", help="relecture humaine d'un échantillon d'articles")
    relire.add_argument("--par", required=True, help="qui relit (prénom)")
    relire.add_argument("--run", help="run à relire (défaut : celui des thèmes du jour)")
    relire.add_argument("--taille", type=int, help="défaut : relecture.taille_echantillon")
    relire.add_argument("--graine", type=int, help="tirage reproductible")

    reference = sous.add_parser("reference", help="jeu de référence de la CI")
    actions_ref = reference.add_subparsers(dest="action", required=True)
    exporter = actions_ref.add_parser("exporter", help="fige les données du dernier run publié")
    exporter.add_argument("--run", help="défaut : le dernier run publié")
    exporter.add_argument("--sortie", type=Path, default=Path("data/evaluation/reference.json.gz"))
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


RECALE = 3  # code de sortie d'un run recalé : la tâche Airflow échoue sans être relancée


def _suivi():
    from gazette.themes import SuiviMLflow

    uri = os.environ.get("MLFLOW_TRACKING_URI")
    if not uri:
        print("MLFLOW_TRACKING_URI non défini : traçage dans la base seulement", file=sys.stderr)
        return None
    return SuiviMLflow(uri)


def _regrouper(conn) -> int:
    """Un run de regroupement, avec les paramètres de la version en service du registre.

    Si config/clustering.yaml (sur main) apporte des paramètres nouveaux, ils deviennent une
    version candidate, évaluée par ce run (cf. gazette.registre).
    """
    from gazette import configuration, registre
    from gazette.embeddings import encodeur_depuis
    from gazette.themes import lancer_run

    chemin = configuration.chemin_configuration()
    branche, commit = registre.etat_git(
        Path(os.environ.get("GAZETTE_DEPOT", chemin.resolve().parent.parent))
    )
    version, pourquoi = registre.preparer_version(
        conn, configuration.charger(chemin), datetime.now(UTC), branche, commit
    )
    print(f"version : {pourquoi}", file=sys.stderr)
    parametres = version["parametres"]
    resume = lancer_run(
        conn, parametres, encodeur_depuis(parametres), _suivi(), version=version["version"]
    )
    print(json.dumps(resume, ensure_ascii=False, default=str))
    return 0


def _evaluer(conn, run_id: str | None) -> int:
    from gazette import evaluation
    from gazette.themes import evaluer_run, run_a_evaluer

    run_id = run_id or run_a_evaluer(conn)
    if run_id is None:
        print("aucun run réussi à évaluer", file=sys.stderr)
        return 1
    resume = evaluer_run(conn, run_id, evaluation.charger(), _suivi())
    print(json.dumps(resume, ensure_ascii=False))
    if resume["verdict"] == "recale":
        print(f"run recalé : {'; '.join(resume['raisons'])}", file=sys.stderr)
        return RECALE
    return 0


def _evaluer_reference(chemin: Path) -> int:
    """En CI : les paramètres du dépôt sur les données de référence, sans base."""
    from gazette import configuration, evaluation, reference

    try:
        resultat = reference.evaluer_reference(
            reference.charger(chemin), configuration.charger(), evaluation.charger()
        )
    except reference.ModeleDifferent as e:
        print(str(e), file=sys.stderr)
        return 2
    print(json.dumps(resultat, ensure_ascii=False, indent=2))
    resume_ci = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume_ci:  # tableau lisible dans l'onglet « Summary » de la CI
        m = resultat["metriques"]
        lignes = [
            f"## Évaluation du regroupement : **{resultat['verdict']}**",
            f"Données de référence : run `{resultat['reference']['run_id']}`, "
            f"{resultat['reference']['nb_articles']} articles, figées il y a "
            f"{resultat['reference']['age_jours']} jour(s).",
            "",
            "| Thèmes | Taille médiane | Plus gros thème | Bruit | Silhouette |",
            "|---:|---:|---:|---:|---:|",
            f"| {m['nb_themes']} | {m['taille_mediane']} | {m['part_plus_gros_theme']:.1%} "
            f"| {m['part_bruit']:.1%} | {m['silhouette'] or 0:.3f} |",
            "",
            *[f"- {r}" for r in resultat["raisons"]],
        ]
        with open(resume_ci, "a", encoding="utf-8") as f:
            f.write("\n".join(lignes) + "\n")
    if resultat["verdict"] == "recale":
        print(f"paramètres recalés : {'; '.join(resultat['raisons'])}", file=sys.stderr)
        return RECALE
    return 0


def _modele(conn, args) -> int:
    from gazette import registre

    if args.action == "en-service":
        version = registre.en_service(conn)
        if version is None:
            print("aucune version en service", file=sys.stderr)
            return 1
        print(json.dumps(version, ensure_ascii=False, indent=2, default=str))
        return 0
    if args.action == "etat":
        print(f"{'version':<8} {'statut':<11} {'promue le (Paris)':<17} {'par':<26} run / commit")
        for v in registre.versions(conn):
            print(
                f"{v['version']:<8} {v['statut']:<11} {_date(v['promue_le']):<17} "
                f"{(v['par_qui'] or ''):<26} {v['run_id'] or '-'} / {(v['commit_git'] or '-')[:7]}"
            )
        print("\ndernières promotions :")
        for h in registre.historique(conn):
            print(
                f"  {_date(h['le'])}  {h['action']:<15} {h['version']:<5} "
                f"(avant : {h['precedente'] or '-'})  par {h['par_qui']}  {h['motif'] or ''}"
            )
        return 0
    try:
        maintenant = datetime.now(UTC)
        if args.action == "promouvoir":
            version = registre.promouvoir(conn, args.version, args.par, maintenant, args.motif)
        else:
            version = registre.retour_arriere(conn, args.par, maintenant, args.motif)
    except registre.ErreurRegistre as e:
        print(str(e), file=sys.stderr)
        return 1
    print(json.dumps({"en_service": version["version"], "par": args.par}, ensure_ascii=False))
    return 0


def _relire(conn, args) -> int:
    from gazette import evaluation, relecture

    run_id = args.run or relecture.run_par_defaut(conn)
    if run_id is None:
        print("aucun thème du jour à relire", file=sys.stderr)
        return 1
    taille = args.taille or evaluation.charger()["relecture"]["taille_echantillon"]
    articles = relecture.echantillon(conn, run_id, taille, args.graine)
    print(f"Relecture du run {run_id} : {len(articles)} articles. Réponses : o / n / p (passer).")
    reponses = []
    for i, a in enumerate(articles, start=1):
        print(f"\n[{i}/{len(articles)}] {a['titre']}  ({a['source']})")
        print(f"   thème : {a['theme']}  ({a['taille']} articles)")
        for voisin in a["voisins"]:
            print(f"     · {voisin}")
        reponse = ""
        while reponse not in ("o", "n", "p"):
            reponse = input("   bien placé ? [o/n/p] ").strip().lower()[:1]
        if reponse == "p":
            continue
        commentaire = input("   commentaire (facultatif) : ").strip()
        reponses.append({**a, "bien_place": reponse == "o", "commentaire": commentaire})
    bilan = relecture.enregistrer(conn, run_id, reponses, args.par)
    suivi = _suivi()
    mlflow_id = conn.execute(
        "SELECT mlflow_run_id FROM runs WHERE run_id = %s", (run_id,)
    ).fetchone()["mlflow_run_id"]
    if suivi and mlflow_id and bilan["part_bien_places"] is not None:
        try:
            suivi.metrique_apres_coup(mlflow_id, "relecture_bien_places", bilan["part_bien_places"])
        except Exception as e:  # MLflow indisponible : la relecture est déjà en base
            print(f"MLflow : {e!r}", file=sys.stderr)
    print(json.dumps(bilan, ensure_ascii=False))
    return 0


def _exporter_reference(conn, args) -> int:
    from gazette import configuration, reference
    from gazette.embeddings import encodeur_depuis

    # Vecteurs calculés avec le modèle de config/clustering.yaml : c'est lui que la PR propose.
    resume = reference.exporter(
        conn, encodeur_depuis(configuration.charger()), args.sortie, args.run
    )
    print(json.dumps(resume, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parametres().parse_args(argv)
    if args.commande == "evaluer" and args.reference:
        return _evaluer_reference(args.reference)  # en CI : pas de base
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

        elif args.commande == "evaluer":
            journal.configurer()
            return _evaluer(conn, args.run)

        elif args.commande == "modele":
            return _modele(conn, args)

        elif args.commande == "relire":
            return _relire(conn, args)

        elif args.commande == "reference":
            return _exporter_reference(conn, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
