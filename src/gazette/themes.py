"""Un run de regroupement par thèmes (TD 5), tracé de bout en bout.

Un run :
1. prend les articles propres publiés dans la fenêtre (les dernières 24 h) ;
2. les vectorise (cache en base, gazette.embeddings) ;
3. les regroupe (HDBSCAN) et nomme chaque thème (c-TF-IDF), avec les paramètres de
   config/clustering.yaml ;
4. range les thèmes dans `themes` et les rattachements dans `articles_themes`, avec le run_id ;
5. trace tout : la fenêtre de données (dates, nombre d'articles, empreinte de l'entrée), le
   modèle et sa révision, les paramètres, les métriques, les artefacts (thèmes nommés,
   affectations). Deux endroits : la table `runs` (on sait en SQL quel run a produit les thèmes
   en base) et MLflow (interface, comparaison des runs, artefacts).
Un run qui échoue est marqué `echoue` dans les deux, avec l'erreur.

Depuis le TD 6, un run réussi n'est pas publié tout de suite : ses thèmes n'apparaissent dans
la vue `themes_du_jour` qu'une fois le run évalué et non recalé (`evaluer_run`, tâche
`evaluer` du DAG). Le run porte aussi la version du registre utilisée (`runs.version`).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import time
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta

import psycopg

from gazette import registre
from gazette.embeddings import articles_de_la_fenetre, texte_article, vectoriser
from gazette.evaluation import evaluer, part_plus_gros_theme
from gazette.journal import evenement
from gazette.regroupement import BRUIT, metriques, nommer, regrouper

EXPERIENCE = "la-gazette-themes"


def empreinte_entree(articles: list[dict]) -> str:
    """Empreinte SHA-256 de l'entrée (id, titre, extrait).

    Deux runs sur exactement les mêmes articles ont la même empreinte.
    """
    h = hashlib.sha256()
    for a in sorted(articles, key=lambda a: a["id"]):
        h.update(f"{a['id']}\t{a['titre']}\t{a.get('resume') or ''}\n".encode())
    return h.hexdigest()


def _a_plat(dico: dict, prefixe: str = "") -> dict:
    """{"regroupement": {"min_samples": 2}} → {"regroupement.min_samples": 2}, pour MLflow."""
    plat = {}
    for cle, valeur in dico.items():
        nom = f"{prefixe}{cle}"
        if isinstance(valeur, dict):
            plat.update(_a_plat(valeur, f"{nom}."))
        else:
            plat[nom] = valeur
    return plat


class SuiviMLflow:
    """Traçage dans un serveur MLflow (MLFLOW_TRACKING_URI). Import tardif de mlflow."""

    def __init__(self, uri: str, experience: str = EXPERIENCE) -> None:
        import mlflow

        self.mlflow = mlflow
        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment(experience)

    def demarrer(self, nom: str, tags: dict) -> str:
        run = self.mlflow.start_run(run_name=nom, tags=tags)
        return run.info.run_id

    def parametres(self, parametres: dict) -> None:
        self.mlflow.log_params(parametres)

    def metriques(self, metriques: dict) -> None:
        self.mlflow.log_metrics({k: v for k, v in metriques.items() if v is not None})

    def artefact_texte(self, texte: str, nom: str) -> None:
        self.mlflow.log_text(texte, nom)

    def etiqueter(self, mlflow_run_id: str, tags: dict) -> None:
        """Ajoute des tags à un run déjà terminé (le verdict, posé par l'évaluation)."""
        from mlflow.tracking import MlflowClient

        client = MlflowClient()
        for cle, valeur in tags.items():
            client.set_tag(mlflow_run_id, cle, str(valeur)[:5000])

    def metrique_apres_coup(self, mlflow_run_id: str, nom: str, valeur: float) -> None:
        from mlflow.tracking import MlflowClient

        MlflowClient().log_metric(mlflow_run_id, nom, valeur)

    def interrompre(self, mlflow_run_id: str) -> None:
        """Clôt en FAILED un run MLflow resté ouvert (tâche arrêtée avant la fin)."""
        from mlflow.tracking import MlflowClient

        MlflowClient().set_terminated(mlflow_run_id, status="FAILED")

    def uri_artefacts(self) -> str:
        return self.mlflow.get_artifact_uri()

    def terminer(self, reussi: bool) -> None:
        self.mlflow.end_run(status="FINISHED" if reussi else "FAILED")


def _artefacts(articles, etiquettes, probabilites, noms, numeros, nb_mots_nom) -> dict[str, str]:
    """Les artefacts d'un run : thèmes nommés (JSON) et affectations (CSV)."""
    themes = []
    for etiquette, numero in sorted(numeros.items(), key=lambda x: x[1]):
        membres = [a for a, e in zip(articles, etiquettes.tolist(), strict=True) if e == etiquette]
        themes.append(
            {
                "numero": numero,
                "nom": " · ".join(noms[etiquette][:nb_mots_nom]),
                "mots_cles": noms[etiquette],
                "taille": len(membres),
                "sources": sorted({a["source"] for a in membres}),
                "exemples": [a["titre"] for a in membres[:5]],
            }
        )
    tampon = io.StringIO()
    ecrivain = csv.writer(tampon)
    ecrivain.writerow(["article_id", "source", "theme", "probabilite", "titre"])
    for a, e, p in zip(articles, etiquettes.tolist(), probabilites.tolist(), strict=True):
        ecrivain.writerow([a["id"], a["source"], numeros.get(e, ""), f"{p:.3f}", a["titre"]])
    return {
        "themes.json": json.dumps(themes, ensure_ascii=False, indent=2),
        "affectations.csv": tampon.getvalue(),
    }


INTERRUPTION_APRES = timedelta(hours=1)  # un run sain dure moins d'une minute
ERREUR_INTERRUPTION = "interrompu : tâche arrêtée avant la fin (délai dépassé, machine en veille)"


def clore_runs_interrompus(conn: psycopg.Connection, suivi, maintenant: datetime) -> list[str]:
    """Marque en échec les runs restés « en cours » depuis plus d'une heure.

    Un run reste « en cours » quand sa tâche est tuée avant la fin (délai dépassé, machine en
    veille, conteneur arrêté) : le code n'a pas pu le clore lui-même. Constaté le 01/12/2026.
    """
    with conn.transaction():
        lignes = conn.execute(
            """
            UPDATE runs SET statut = 'echoue', fin = %s, erreur = %s
            WHERE statut = 'en_cours' AND debut < %s
            RETURNING run_id, mlflow_run_id
            """,
            (maintenant, ERREUR_INTERRUPTION, maintenant - INTERRUPTION_APRES),
        ).fetchall()
    for ligne in lignes:
        if suivi is not None and ligne["mlflow_run_id"]:
            try:
                suivi.interrompre(ligne["mlflow_run_id"])
            except Exception as e:  # le serveur MLflow ne doit pas empêcher le run du jour
                evenement(
                    logging.WARNING, "run_mlflow_non_clos", run_id=ligne["run_id"], erreur=repr(e)
                )
        evenement(logging.WARNING, "run_themes_interrompu", run_id=ligne["run_id"])
    return [ligne["run_id"] for ligne in lignes]


def lancer_run(
    conn: psycopg.Connection,
    config: dict,
    encodeur,
    suivi=None,
    maintenant: datetime | None = None,
    version: str | None = None,
) -> dict:
    """Exécute et trace un run. Renvoie son résumé (run_id, métriques, thèmes).

    `version` : la version du registre dont viennent les paramètres (`config`).
    Les thèmes sont écrits, mais publiés seulement après l'évaluation (`evaluer_run`).
    """
    t0 = time.monotonic()
    maintenant = maintenant or datetime.now(UTC)
    clore_runs_interrompus(conn, suivi, maintenant)
    fenetre = (maintenant - timedelta(hours=config["fenetre_heures"]), maintenant)
    run_id = maintenant.strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6]
    articles = articles_de_la_fenetre(conn, *fenetre)
    empreinte = empreinte_entree(articles)
    nb_mots_nom = config["nommage"]["nb_mots_nom"]

    with conn.transaction():
        conn.execute(
            """
            INSERT INTO runs (run_id, debut, statut, fenetre_debut, fenetre_fin, nb_articles,
                hash_entree, modele, revision, parametres, version)
            VALUES (%s, %s, 'en_cours', %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (run_id, maintenant, *fenetre, len(articles), empreinte, encodeur.nom,
             encodeur.revision, json.dumps(config), version),
        )  # fmt: skip

    mlflow_run_id = None
    if suivi is not None:
        mlflow_run_id = suivi.demarrer(
            run_id,
            {
                "gazette.run_id": run_id,
                "modele": encodeur.nom,
                "revision": encodeur.revision,
                "version": version or "hors registre",
            },  # fmt: skip
        )
        # Enregistré tout de suite, pas seulement à la fin : si la tâche est tuée en cours de
        # route, on sait quel run MLflow clore (cf. clore_runs_interrompus).
        with conn.transaction():
            conn.execute(
                "UPDATE runs SET mlflow_run_id = %s WHERE run_id = %s", (mlflow_run_id, run_id)
            )
        suivi.parametres(
            {
                **_a_plat(config),
                "donnees.fenetre_debut": fenetre[0].isoformat(),
                "donnees.fenetre_fin": fenetre[1].isoformat(),
                "donnees.nb_articles": len(articles),
                "donnees.hash_entree": empreinte,
                "embeddings.modele_utilise": encodeur.nom,
                "embeddings.revision_utilisee": encodeur.revision,
            }
        )

    try:
        vecteurs = vectoriser(conn, articles, encodeur)
        etiquettes, probabilites = regrouper(vecteurs.matrice, config["regroupement"])
        textes = [texte_article(a) for a in articles]
        noms = nommer(textes, etiquettes, config["nommage"]["nb_mots_cles"])
        # Thèmes numérotés du plus grand au plus petit : le thème 1 est le plus gros du jour.
        tailles = Counter(t for t in etiquettes.tolist() if t != BRUIT)
        numeros = {
            etiquette: i
            for i, (etiquette, _) in enumerate(
                sorted(tailles.items(), key=lambda x: (-x[1], x[0])), start=1
            )
        }
        mesures = {
            **metriques(vecteurs.matrice, etiquettes),
            "embeddings_calcules": vecteurs.calcules,
            "embeddings_en_cache": vecteurs.en_cache,
            "duree_s": round(time.monotonic() - t0, 2),
        }
        mesures["part_plus_gros_theme"] = round(part_plus_gros_theme(mesures), 4)
        artefacts = _artefacts(articles, etiquettes, probabilites, noms, numeros, nb_mots_nom)

        with conn.transaction():
            ids_themes = {}
            for etiquette, numero in numeros.items():
                ids_themes[etiquette] = conn.execute(
                    """
                    INSERT INTO themes (run_id, numero, nom, mots_cles, taille)
                    VALUES (%s, %s, %s, %s, %s) RETURNING id
                    """,
                    (run_id, numero, " · ".join(noms[etiquette][:nb_mots_nom]),
                     noms[etiquette], tailles[etiquette]),
                ).fetchone()["id"]  # fmt: skip
            for a, etiquette, p in zip(
                articles, etiquettes.tolist(), probabilites.tolist(), strict=True
            ):
                conn.execute(
                    "INSERT INTO articles_themes (run_id, article_id, theme_id, probabilite)"
                    " VALUES (%s, %s, %s, %s)",
                    (run_id, a["id"], ids_themes.get(etiquette), float(p)),
                )
            uri = None
            if suivi is not None:
                suivi.metriques(mesures)
                for nom, contenu in artefacts.items():
                    suivi.artefact_texte(contenu, nom)
                suivi.artefact_texte(
                    json.dumps(config, ensure_ascii=False, indent=2), "config.json"
                )
                uri = suivi.uri_artefacts()
            conn.execute(
                """
                UPDATE runs SET statut = 'reussi', fin = %s, mlflow_run_id = %s,
                    metriques = %s, artefacts = %s
                WHERE run_id = %s
                """,
                (datetime.now(UTC), mlflow_run_id, json.dumps(mesures),
                 json.dumps({"mlflow": uri, "fichiers": sorted([*artefacts, "config.json"])}),
                 run_id),
            )  # fmt: skip
    except Exception as erreur:
        with conn.transaction():
            conn.execute(
                "UPDATE runs SET statut = 'echoue', fin = %s, erreur = %s, mlflow_run_id = %s"
                " WHERE run_id = %s",
                (datetime.now(UTC), repr(erreur)[:1000], mlflow_run_id, run_id),
            )
        if suivi is not None:
            suivi.terminer(reussi=False)
        evenement(logging.ERROR, "run_themes_echoue", run_id=run_id, erreur=repr(erreur))
        raise

    if suivi is not None:
        suivi.terminer(reussi=True)
    resume = {
        "run_id": run_id,
        "mlflow_run_id": mlflow_run_id,
        "version": version,
        "metriques": mesures,
        "themes": [
            {"numero": numeros[t], "nom": " · ".join(noms[t][:3]), "taille": tailles[t]}
            for t in sorted(numeros, key=numeros.get)
        ],
    }
    evenement(logging.INFO, "run_themes_termine", **{k: resume[k] for k in ("run_id", "metriques")})
    return resume


def run_a_evaluer(conn: psycopg.Connection) -> str | None:
    """Le dernier run réussi pas encore évalué."""
    ligne = conn.execute(
        "SELECT run_id FROM runs WHERE statut = 'reussi' AND verdict IS NULL"
        " ORDER BY debut DESC LIMIT 1"
    ).fetchone()
    return ligne["run_id"] if ligne else None


def evaluer_run(
    conn: psycopg.Connection,
    run_id: str,
    config_evaluation: dict,
    suivi=None,
    maintenant: datetime | None = None,
) -> dict:
    """Évalue un run réussi : verdict enregistré, thèmes publiés ou retirés, registre à jour.

    - accepté ou revue : les thèmes du run deviennent les thèmes du jour ; si le run évaluait
      une version candidate, elle est promue en production ;
    - recalé : les thèmes du run sont retirés de la base (ils restent dans les artefacts
      MLflow, themes.json et affectations.csv) et les thèmes du jour ne changent pas ; une
      version candidate est marquée « recalee ».
    """
    maintenant = maintenant or datetime.now(UTC)
    run = conn.execute("SELECT * FROM runs WHERE run_id = %s", (run_id,)).fetchone()
    if run is None or run["statut"] != "reussi":
        raise ValueError(f"run {run_id} introuvable ou pas réussi")

    resultat = evaluer(conn, run["metriques"], config_evaluation, run["debut"], run_id)
    with conn.transaction():
        conn.execute(
            "UPDATE runs SET verdict = %s, raisons = %s, evalue_le = %s WHERE run_id = %s",
            (resultat.verdict, json.dumps(resultat.raisons, ensure_ascii=False), maintenant,
             run_id),
        )  # fmt: skip
        if not resultat.publie:
            conn.execute("DELETE FROM articles_themes WHERE run_id = %s", (run_id,))
            conn.execute("DELETE FROM themes WHERE run_id = %s", (run_id,))

    version = None
    if run["version"]:
        version = conn.execute(
            "SELECT * FROM versions_modele WHERE version = %s", (run["version"],)
        ).fetchone()
    promotion = None
    if version is not None and version["statut"] == "candidat":
        motif = f"run {run_id} : {resultat.verdict}"
        if resultat.publie:
            registre.promouvoir(
                conn, version["version"], registre.PIPELINE, maintenant, motif, run_id=run_id
            )
            promotion = f"{version['version']} promue en production"
        else:
            registre.recaler(
                conn, version["version"], run_id, maintenant, f"{motif} — {resultat.raisons}"
            )
            promotion = f"{version['version']} recalée : la version en service ne change pas"

    if suivi is not None and run["mlflow_run_id"]:
        try:
            suivi.etiqueter(
                run["mlflow_run_id"],
                {"verdict": resultat.verdict, "raisons": "; ".join(resultat.raisons) or "-"},
            )
        except Exception as e:  # MLflow indisponible : le verdict est déjà en base
            evenement(logging.WARNING, "verdict_mlflow_non_pose", run_id=run_id, erreur=repr(e))

    resume = {
        "run_id": run_id,
        "version": run["version"],
        "verdict": resultat.verdict,
        "raisons": resultat.raisons,
        "promotion": promotion,
    }
    niveaux = {"accepte": logging.INFO, "revue": logging.WARNING}
    niveau = niveaux.get(resultat.verdict, logging.ERROR)
    evenement(niveau, "run_themes_evalue", **resume)
    return resume
