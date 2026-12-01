"""Regroupement par thèmes : run complet, traçage, reproductibilité, échec (TD 5)."""

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from gazette.configuration import charger
from gazette.embeddings import EncodeurHachage as _EncodeurHachage
from gazette.regroupement import BRUIT, jetons, metriques, nommer, regrouper
from gazette.themes import empreinte_entree, lancer_run

MAINTENANT = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


class EncodeurHachage(_EncodeurHachage):
    """Faux encodeur à 512 dimensions : avec 64, deux mots sans rapport tombent parfois dans la
    même case et rapprochent artificiellement deux titres (constaté sur ce jeu de test)."""

    def __init__(self):
        super().__init__(dimensions=512)


RACINE = Path(__file__).parent.parent

# Trois sujets bien distincts, quatre titres chacun, et deux articles isolés (bruit attendu).
TITRES = [
    "Sarkozy condamné financement libyen cour appel",
    "Financement libyen Sarkozy condamné en appel",
    "Sarkozy reconnu coupable financement libyen",
    "Affaire financement libyen Sarkozy condamné",
    "Espagne élections législatives victoire droite Feijoo",
    "Élections législatives Espagne la droite gagne Feijoo",
    "Espagne législatives droite Feijoo vainqueur élections",
    "Feijoo droite Espagne victoire élections législatives",
    "Rugby XV de France bat Afrique du Sud finale",
    "Finale rugby XV de France Afrique du Sud victoire",
    "XV de France rugby finale victoire Afrique du Sud",
    "Rugby finale Afrique du Sud XV de France gagne",
    "Recette de la tarte aux pommes du dimanche",
    "Un chat retrouvé après trois semaines de fugue",
]
CONFIG = {
    "fenetre_heures": 24,
    "embeddings": {"modele": "test/hachage", "revision": "v1", "taille_lot": 64},
    "regroupement": {"algorithme": "hdbscan", "min_cluster_size": 3, "min_samples": 2,
                     "metric": "euclidean", "cluster_selection_method": "eom"},
    "nommage": {"methode": "ctfidf", "nb_mots_cles": 5, "nb_mots_nom": 3},
}  # fmt: skip


# Seuils qui laissent passer le petit jeu de test (14 articles, 3 thèmes).
EVALUATION_PERMISSIVE = {
    "seuils": {"nb_articles_min": 1, "nb_themes_min": 1},
    "derive": {"jours_consecutifs": 2},
    "relecture": {"taille_echantillon": 10},
}


class FauxSuivi:
    """Remplace le serveur MLflow : garde tout ce qu'on lui envoie."""

    def __init__(self):
        self.tags, self.params, self.metrics, self.artefacts = {}, {}, {}, {}
        self.statut = None

    def demarrer(self, nom, tags):
        self.nom, self.tags = nom, tags
        return "mlflow-123"

    def parametres(self, p):
        self.params.update(p)

    def metriques(self, m):
        self.metrics.update(m)

    def artefact_texte(self, texte, nom):
        self.artefacts[nom] = texte

    def uri_artefacts(self):
        return "mlflow-artifacts:/1/mlflow-123/artifacts"

    def terminer(self, reussi):
        self.statut = "FINISHED" if reussi else "FAILED"

    def interrompre(self, mlflow_run_id):
        self.interrompus = [*getattr(self, "interrompus", []), mlflow_run_id]


def inserer(conn, titres=TITRES, publie=MAINTENANT - timedelta(hours=2)):
    conn.execute("INSERT INTO sources (nom, type, url_flux) VALUES ('Test', 'PQN', 'https://x')")
    for i, titre in enumerate(titres):
        conn.execute(
            """
            INSERT INTO articles_propres (id, source, lien, titre, resume, publie_le,
                recupere_le, titre_normalise, fichier_brut, traite_le)
            VALUES (%s, 'Test', %s, %s, '', %s, %s, '', 'x.json', %s)
            """,
            (f"a{i:02d}", f"https://x/{i}", titre, publie, MAINTENANT, MAINTENANT),
        )


def test_run_complet_et_trace(conn):
    inserer(conn)
    suivi = FauxSuivi()

    resume = lancer_run(conn, CONFIG, EncodeurHachage(), suivi, maintenant=MAINTENANT)

    # Les thèmes : trois sujets retrouvés. Les deux articles isolés sont dans le bruit, ou
    # rattachés faiblement : avec si peu de points, HDBSCAN peut accrocher un isolé à un thème
    # avec une probabilité basse (constaté : 0,41 contre 0,82 à 1 pour les vrais membres).
    assert resume["metriques"]["nb_themes"] == 3
    assert resume["metriques"]["part_bruit"] > 0
    isoles = conn.execute(
        "SELECT theme_id, probabilite FROM articles_themes WHERE article_id IN ('a12', 'a13')"
    ).fetchall()
    assert all(r["theme_id"] is None or r["probabilite"] < 0.5 for r in isoles)
    for groupe in (
        ("a00", "a01", "a02", "a03"),
        ("a04", "a05", "a06", "a07"),
        ("a08", "a09", "a10", "a11"),
    ):
        themes = {
            r["theme_id"]
            for r in conn.execute(
                "SELECT theme_id FROM articles_themes WHERE article_id = ANY(%s)", (list(groupe),)
            )
        }
        assert len(themes) == 1 and None not in themes  # chaque sujet : un seul thème
    mots_cles = " ".join(
        " ".join(r["mots_cles"]) for r in conn.execute("SELECT mots_cles FROM themes")
    )
    for mot in ("sarkozy", "espagne", "rugby"):
        assert mot in mots_cles

    # En base : le run, ses thèmes, les rattachements (le bruit avec un thème NULL).
    run = conn.execute("SELECT * FROM runs").fetchone()
    assert (run["statut"], run["nb_articles"], run["mlflow_run_id"]) == ("reussi", 14, "mlflow-123")
    assert run["hash_entree"] == empreinte_entree(
        conn.execute("SELECT id, titre, resume FROM articles_propres").fetchall()
    )
    assert run["parametres"]["regroupement"]["min_cluster_size"] == 3
    assert run["metriques"]["nb_themes"] == 3
    assert set(run["artefacts"]["fichiers"]) == {"themes.json", "affectations.csv", "config.json"}
    tailles = [r["taille"] for r in conn.execute("SELECT taille FROM themes ORDER BY numero")]
    rattaches = conn.execute(
        "SELECT count(*) FILTER (WHERE theme_id IS NULL) AS bruit, count(*) AS total"
        " FROM articles_themes"
    ).fetchone()
    assert rattaches["total"] == 14
    assert sum(tailles) + rattaches["bruit"] == 14  # chaque article : un thème ou le bruit
    assert tailles == sorted(tailles, reverse=True)  # thème 1 = le plus gros

    # Dans MLflow : données, modèle, paramètres, métriques, artefacts.
    assert suivi.tags["gazette.run_id"] == resume["run_id"]
    assert suivi.params["donnees.nb_articles"] == 14
    assert suivi.params["donnees.hash_entree"] == run["hash_entree"]
    assert suivi.params["embeddings.modele_utilise"] == "test/hachage"
    assert suivi.params["regroupement.min_samples"] == 2
    assert {"nb_themes", "taille_mediane", "part_bruit", "silhouette"} <= set(suivi.metrics)
    themes_json = json.loads(suivi.artefacts["themes.json"])
    assert [t["taille"] for t in themes_json] == tailles
    lignes = list(csv.DictReader(io.StringIO(suivi.artefacts["affectations.csv"])))
    assert len(lignes) == 14
    assert suivi.statut == "FINISHED"


def test_themes_du_jour_viennent_du_dernier_run_reussi_et_evalue(conn):
    """TD 6 : un run n'est publié qu'une fois évalué (et pas recalé)."""
    from gazette.themes import evaluer_run

    inserer(conn)
    premier = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT)
    evaluer_run(conn, premier["run_id"], EVALUATION_PERMISSIVE)
    second = lancer_run(
        conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT + timedelta(minutes=5)
    )

    def publies():
        return {r["run_id"] for r in conn.execute("SELECT DISTINCT run_id FROM themes_du_jour")}

    assert publies() == {premier["run_id"]}  # le second n'est pas encore évalué
    evaluer_run(conn, second["run_id"], EVALUATION_PERMISSIVE)
    assert publies() == {second["run_id"]}


def test_reproductible_meme_entree_memes_themes(conn):
    inserer(conn)
    a = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT)
    b = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT + timedelta(minutes=5))

    hashs = {r["hash_entree"] for r in conn.execute("SELECT hash_entree FROM runs")}
    assert len(hashs) == 1
    assert a["themes"] == b["themes"]
    assert b["metriques"]["embeddings_en_cache"] == 14  # second run : rien n'est recalculé


def test_run_qui_echoue_est_trace(conn):
    inserer(conn)
    suivi = FauxSuivi()

    class EncodeurEnPanne(EncodeurHachage):
        def encoder(self, textes):
            raise RuntimeError("modèle introuvable")

    with pytest.raises(RuntimeError):
        lancer_run(conn, CONFIG, EncodeurEnPanne(), suivi, maintenant=MAINTENANT)

    run = conn.execute("SELECT statut, erreur FROM runs").fetchone()
    assert run["statut"] == "echoue" and "modèle introuvable" in run["erreur"]
    assert suivi.statut == "FAILED"
    assert conn.execute("SELECT count(*) AS n FROM themes").fetchone()["n"] == 0


def test_fenetre_vide(conn):
    resume = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT)

    assert (resume["metriques"]["nb_articles"], resume["metriques"]["nb_themes"]) == (0, 0)


# --- Sans base : regroupement, nommage, configuration -----------------------------------


def test_trop_peu_d_articles_tout_est_bruit():
    etiquettes, _ = regrouper(np.eye(2, dtype=np.float32), CONFIG["regroupement"])

    assert etiquettes.tolist() == [BRUIT, BRUIT]


def test_nommer_garde_les_mots_qui_distinguent():
    textes = [
        "France Sarkozy procès",
        "France Sarkozy appel",
        "France rugby finale",
        "France rugby XV",
    ]
    noms = nommer(textes, np.array([0, 0, 1, 1]), nb_mots=2)

    assert noms[0][0] == "sarkozy" and noms[1][0] == "rugby"
    assert "france" not in noms[0][:1]  # présent partout : peu discriminant


def test_jetons_apostrophes_typographiques():
    # Constaté sur les thèmes du 30/11 : « lalaska », « dassises ».
    assert jetons("Séisme en l’Alaska, cour d’assises") == ["seisme", "alaska", "cour", "assises"]


def test_jetons_sans_mots_vides_ni_accents():
    assert jetons("Élections : la droite et le Président à Paris") == [
        "elections", "droite", "president", "paris",
    ]  # fmt: skip


def test_metriques_avec_bruit():
    matrice = np.array([[1, 0], [1, 0.1], [0, 1], [0.1, 1], [1, 1]], dtype=np.float32)
    m = metriques(matrice, np.array([0, 0, 1, 1, BRUIT]))

    assert (m["nb_themes"], m["taille_mediane"], m["part_bruit"]) == (2, 2.0, 0.2)
    assert m["silhouette"] > 0.5


def test_configuration_du_depot():
    config = charger(RACINE / "config" / "clustering.yaml")

    assert config["fenetre_heures"] == 24
    assert config["regroupement"]["algorithme"] == "hdbscan"
    assert len(config["embeddings"]["revision"]) == 40  # révision épinglée (sha Git)


# --- Run tué en cours de route (constaté le 01/12 : délai dépassé, machine en veille) ------


class TacheTuee(BaseException):
    """Comme un arrêt brutal de la tâche : pas une Exception, le code ne peut pas la rattraper."""


def test_run_tue_reste_en_cours_avec_son_id_mlflow(conn):
    inserer(conn)

    class EncodeurTue(EncodeurHachage):
        def encoder(self, textes):
            raise TacheTuee()

    with pytest.raises(TacheTuee):
        lancer_run(conn, CONFIG, EncodeurTue(), FauxSuivi(), maintenant=MAINTENANT)

    run = conn.execute("SELECT statut, mlflow_run_id FROM runs").fetchone()
    # L'id MLflow est enregistré dès le début : on saura quel run MLflow clore.
    assert (run["statut"], run["mlflow_run_id"]) == ("en_cours", "mlflow-123")


def test_le_run_suivant_clot_les_runs_interrompus(conn):
    inserer(conn)

    class EncodeurTue(EncodeurHachage):
        def encoder(self, textes):
            raise TacheTuee()

    with pytest.raises(TacheTuee):
        lancer_run(conn, CONFIG, EncodeurTue(), FauxSuivi(), maintenant=MAINTENANT)
    suivi = FauxSuivi()

    lancer_run(conn, CONFIG, EncodeurHachage(), suivi, maintenant=MAINTENANT + timedelta(hours=2))

    statuts = [r["statut"] for r in conn.execute("SELECT statut FROM runs ORDER BY debut")]
    erreur = conn.execute("SELECT erreur FROM runs ORDER BY debut LIMIT 1").fetchone()["erreur"]
    assert statuts == ["echoue", "reussi"]
    assert erreur.startswith("interrompu")
    assert suivi.interrompus == ["mlflow-123"]  # clos aussi dans MLflow


def test_un_run_recent_en_cours_n_est_pas_clos(conn):
    from gazette.themes import clore_runs_interrompus

    inserer(conn)

    class EncodeurTue(EncodeurHachage):
        def encoder(self, textes):
            raise TacheTuee()

    with pytest.raises(TacheTuee):
        lancer_run(conn, CONFIG, EncodeurTue(), maintenant=MAINTENANT)

    # 20 minutes plus tard : il tourne peut-être encore, on n'y touche pas.
    assert clore_runs_interrompus(conn, None, MAINTENANT + timedelta(minutes=20)) == []


def test_modele_charge_sans_reseau_puis_telecharge_si_absent(monkeypatch):
    import sys
    import types

    from gazette.embeddings import EncodeurSentenceTransformers

    appels = []

    class FauxModele:
        def __init__(self, nom, local_files_only=False, **options):
            appels.append(local_files_only)
            if local_files_only and len(appels) == 1:
                raise OSError("pas en cache")

        def encode(self, textes, **options):
            return np.ones((len(textes), 4), dtype=np.float32)

    monkeypatch.setitem(
        sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=FauxModele)
    )
    EncodeurSentenceTransformers("m", "r").encoder(["a"])  # pas en cache : téléchargé
    EncodeurSentenceTransformers("m", "r").encoder(["a"])  # en cache : aucun appel réseau

    assert appels == [True, False, True]
