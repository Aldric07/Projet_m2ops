"""TD 6 : évaluation avec seuils et dérive, registre de versions, promotion, retour arrière,
relecture, jeu de référence de la CI."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from test_themes import CONFIG, MAINTENANT, EncodeurHachage, FauxSuivi, inserer

from gazette import registre
from gazette.cli import RECALE, main
from gazette.evaluation import ACCEPTE, REVUE, charger, evaluer
from gazette.evaluation import RECALE as V_RECALE
from gazette.reference import ModeleDifferent, evaluer_reference, exporter
from gazette.reference import charger as charger_reference
from gazette.relecture import echantillon, enregistrer
from gazette.themes import evaluer_run, lancer_run

RACINE = Path(__file__).parent.parent

EVALUATION = {
    "seuils": {
        "nb_articles_min": 10,
        "silhouette_min": 0.10,
        "part_bruit_max": 0.75,
        "nb_themes_min": 2,
        "part_plus_gros_theme_max": 0.5,
    },
    "derive": {"jours_consecutifs": 2, "part_bruit_max": 0.10},
    "relecture": {"taille_echantillon": 5},
}
BONNES = {"nb_articles": 400, "nb_themes": 30, "taille_max": 30, "part_bruit": 0.05,
          "silhouette": 0.35}  # fmt: skip


# --- Le verdict ---------------------------------------------------------------------------


def test_un_bon_run_est_accepte():
    assert evaluer(None, BONNES, EVALUATION, MAINTENANT).verdict == ACCEPTE


@pytest.mark.parametrize(
    ("changement", "seuil"),
    [
        ({"nb_articles": 5}, "nb_articles_min"),
        ({"silhouette": 0.05}, "silhouette_min"),
        ({"silhouette": None}, "silhouette_min"),
        ({"part_bruit": 0.8}, "part_bruit_max"),
        ({"nb_themes": 1}, "nb_themes_min"),
        ({"taille_max": 300}, "part_plus_gros_theme_max"),  # un thème géant : 75 %
    ],
)
def test_chaque_seuil_dur_recale(changement, seuil):
    verdict = evaluer(None, {**BONNES, **changement}, EVALUATION, MAINTENANT)

    assert verdict.verdict == V_RECALE
    assert any(seuil in r for r in verdict.raisons)


def ajouter_run(conn, quand, metriques):
    conn.execute(
        """
        INSERT INTO runs (run_id, debut, statut, fenetre_debut, fenetre_fin, modele, revision,
            parametres, metriques)
        VALUES (%s, %s, 'reussi', %s, %s, 'm', 'r', '{}', %s)
        """,
        (f"run-{quand:%m%d%H%M}", quand, quand, quand, json.dumps(metriques)),
    )


def test_derive_deux_jours_de_suite_donne_revue(conn):
    hier = MAINTENANT - timedelta(days=1)
    ajouter_run(conn, hier, {**BONNES, "part_bruit": 0.2})  # au-dessus du seuil de dérive
    aujourd_hui = {**BONNES, "part_bruit": 0.3}

    verdict = evaluer(conn, aujourd_hui, EVALUATION, MAINTENANT)

    assert verdict.verdict == REVUE
    assert "part_bruit_max" in verdict.raisons[0] and "2 jours de suite" in verdict.raisons[0]


def test_derive_un_seul_jour_reste_accepte(conn):
    ajouter_run(conn, MAINTENANT - timedelta(days=1), BONNES)  # hier : rien d'anormal

    verdict = evaluer(conn, {**BONNES, "part_bruit": 0.3}, EVALUATION, MAINTENANT)

    assert verdict.verdict == ACCEPTE


def test_derive_jour_manquant_rompt_la_serie(conn):
    ajouter_run(conn, MAINTENANT - timedelta(days=2), {**BONNES, "part_bruit": 0.3})

    verdict = evaluer(conn, {**BONNES, "part_bruit": 0.3}, EVALUATION, MAINTENANT)

    assert verdict.verdict == ACCEPTE  # pas de run hier : pas « deux jours de suite »


def test_configuration_evaluation_du_depot():
    config = charger(RACINE / "config" / "evaluation.yaml")

    assert config["seuils"]["part_bruit_max"] < 0.8  # « pas 80 % de bruit »
    assert config["derive"]["jours_consecutifs"] >= 2
    assert config["relecture"]["taille_echantillon"] == 10


# --- L'évaluation dans le pipeline ---------------------------------------------------------


def test_run_recale_ne_touche_pas_aux_themes_en_base(conn):
    inserer(conn)
    bon = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT)
    evaluer_run(conn, bon["run_id"], EVALUATION)
    mauvais = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT + timedelta(1))
    exigeant = {**EVALUATION, "seuils": {**EVALUATION["seuils"], "nb_themes_min": 50}}
    suivi = FauxSuivi()
    suivi.etiquettes = {}
    suivi.etiqueter = lambda mid, tags: suivi.etiquettes.update(tags)
    conn.execute(
        "UPDATE runs SET mlflow_run_id = 'mlflow-9' WHERE run_id = %s", (mauvais["run_id"],)
    )

    resume = evaluer_run(conn, mauvais["run_id"], exigeant, suivi)

    assert resume["verdict"] == "recale"
    run = conn.execute("SELECT * FROM runs WHERE run_id = %s", (mauvais["run_id"],)).fetchone()
    assert run["verdict"] == "recale"
    assert any("nb_themes_min" in r for r in run["raisons"])
    assert suivi.etiquettes["verdict"] == "recale"
    # Ses thèmes sont retirés ; les thèmes du jour restent ceux du bon run.
    assert (
        conn.execute(
            "SELECT count(*) AS n FROM themes WHERE run_id = %s", (mauvais["run_id"],)
        ).fetchone()["n"]
        == 0
    )
    publies = {r["run_id"] for r in conn.execute("SELECT run_id FROM themes_du_jour")}
    assert publies == {bon["run_id"]}


# --- Le registre --------------------------------------------------------------------------


def params(min_samples=2):
    return {**CONFIG, "regroupement": {**CONFIG["regroupement"], "min_samples": min_samples}}


def test_registre_vide_initialise_v1_en_production(conn):
    version, pourquoi = registre.preparer_version(conn, params(), MAINTENANT, "main", "abc")

    assert (version["version"], version["statut"]) == ("v1", "production")
    assert "initialisation" in pourquoi
    assert conn.execute("SELECT * FROM version_en_service").fetchone()["version"] == "v1"
    assert registre.historique(conn)[0]["action"] == "initialisation"


def test_parametres_inchanges_la_production_tourne(conn):
    registre.preparer_version(conn, params(), MAINTENANT)

    version, _ = registre.preparer_version(conn, params(), MAINTENANT)

    assert version["version"] == "v1" and len(registre.versions(conn)) == 1


def test_nouveaux_parametres_sur_main_deviennent_candidats(conn):
    registre.preparer_version(conn, params(), MAINTENANT)

    version, pourquoi = registre.preparer_version(conn, params(3), MAINTENANT, "main", "def")

    assert (version["version"], version["statut"], version["commit_git"]) == (
        "v2",
        "candidat",
        "def",
    )
    assert registre.en_service(conn)["version"] == "v1"  # pas encore promue
    assert "candidate" in pourquoi


def test_parametres_d_une_autre_branche_ignores(conn):
    registre.preparer_version(conn, params(), MAINTENANT)

    version, pourquoi = registre.preparer_version(conn, params(3), MAINTENANT, "feat/essai")

    assert version["version"] == "v1" and len(registre.versions(conn)) == 1
    assert "feat/essai" in pourquoi


def candidat_evalue(conn, evaluation):
    """Le circuit complet : v1 en service, v2 candidate, run avec v2, évaluation."""
    inserer(conn)
    registre.preparer_version(conn, params(), MAINTENANT)
    v2, _ = registre.preparer_version(conn, params(3), MAINTENANT, "main")
    run = lancer_run(conn, v2["parametres"], EncodeurHachage(), maintenant=MAINTENANT,
                     version="v2")  # fmt: skip
    return run, evaluer_run(conn, run["run_id"], evaluation, maintenant=MAINTENANT)


def test_candidat_accepte_est_promu(conn):
    run, resume = candidat_evalue(conn, EVALUATION)

    assert resume["promotion"] == "v2 promue en production"
    v2 = registre.en_service(conn)
    assert (v2["version"], v2["run_id"], v2["par_qui"]) == ("v2", run["run_id"], registre.PIPELINE)
    statuts = {v["version"]: v["statut"] for v in registre.versions(conn)}
    assert statuts == {"v1": "archivee", "v2": "production"}


def test_candidat_recale_ne_change_pas_la_production(conn):
    exigeant = {**EVALUATION, "seuils": {**EVALUATION["seuils"], "nb_themes_min": 50}}

    _, resume = candidat_evalue(conn, exigeant)

    assert "recalée" in resume["promotion"]
    assert registre.en_service(conn)["version"] == "v1"
    statuts = {v["version"]: v["statut"] for v in registre.versions(conn)}
    assert statuts == {"v1": "production", "v2": "recalee"}
    # Le lendemain, les mêmes paramètres ne sont pas réessayés : v1 tourne.
    version, pourquoi = registre.preparer_version(conn, params(3), MAINTENANT, "main")
    assert version["version"] == "v1" and "recalee" in pourquoi


def test_retour_arriere_puis_retour_a_l_actuelle(conn):
    """Le test demandé au TD : revenir à la précédente, puis revenir à l'actuelle."""
    candidat_evalue(conn, EVALUATION)  # v2 en production, v1 archivée

    registre.retour_arriere(conn, "Kevin", MAINTENANT + timedelta(hours=1), "test du TD 6")
    assert registre.en_service(conn)["version"] == "v1"
    # Le lendemain, la config du dépôt (= v2, déjà connue) ne repromeut pas v2.
    assert registre.preparer_version(conn, params(3), MAINTENANT, "main")[0]["version"] == "v1"

    registre.retour_arriere(conn, "Kevin", MAINTENANT + timedelta(hours=2))
    assert registre.en_service(conn)["version"] == "v2"

    actions = [(h["action"], h["version"], h["precedente"]) for h in registre.historique(conn)]
    assert actions[:3] == [
        ("retour_arriere", "v2", "v1"),
        ("retour_arriere", "v1", "v2"),
        ("promotion", "v2", "v1"),
    ]
    assert registre.historique(conn)[1]["par_qui"] == "Kevin"


def test_retour_arriere_sans_precedente(conn):
    registre.preparer_version(conn, params(), MAINTENANT)

    with pytest.raises(registre.ErreurRegistre, match="pas de version précédente"):
        registre.retour_arriere(conn, "Kevin", MAINTENANT)


def test_promouvoir_inconnue_ou_deja_en_service(conn):
    registre.preparer_version(conn, params(), MAINTENANT)

    with pytest.raises(registre.ErreurRegistre, match="inconnue"):
        registre.promouvoir(conn, "v9", "Kevin", MAINTENANT)
    with pytest.raises(registre.ErreurRegistre, match="déjà en service"):
        registre.promouvoir(conn, "v1", "Kevin", MAINTENANT)


def test_etat_git(tmp_path):
    assert registre.etat_git(tmp_path) == (None, None)
    (tmp_path / ".git" / "refs" / "heads").mkdir(parents=True)
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (tmp_path / ".git" / "refs" / "heads" / "main").write_text("abc123\n")
    assert registre.etat_git(tmp_path) == ("main", "abc123")
    (tmp_path / ".git" / "refs" / "heads" / "main").unlink()
    (tmp_path / ".git" / "packed-refs").write_text("# pack\ndef456 refs/heads/main\n")
    assert registre.etat_git(tmp_path) == ("main", "def456")


def test_cli_modele(conn, url_bdd, capsys):
    candidat_evalue(conn, EVALUATION)
    base = ["--database-url", url_bdd, "modele"]

    assert main([*base, "en-service"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == "v2"
    assert main([*base, "retour-arriere", "--par", "Kevin", "--motif", "essai"]) == 0
    assert json.loads(capsys.readouterr().out) == {"en_service": "v1", "par": "Kevin"}
    assert main([*base, "promouvoir", "v2", "--par", "Kevin"]) == 0
    assert main([*base, "etat"]) == 0
    sortie = capsys.readouterr().out
    assert "v2       production" in sortie and "retour_arriere" in sortie


# --- La relecture humaine ------------------------------------------------------------------


def test_relecture_enregistree_sur_le_run(conn):
    inserer(conn)
    run = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT)
    tires = echantillon(conn, run["run_id"], 5, graine=1)

    assert len(tires) == 5 and all(a["theme"] and a["voisins"] for a in tires)
    assert tires == echantillon(conn, run["run_id"], 5, graine=1)  # tirage reproductible
    reponses = [{**a, "bien_place": i != 0, "commentaire": "doute"} for i, a in enumerate(tires)]
    bilan = enregistrer(conn, run["run_id"], reponses, "Kevin")

    assert (bilan["relus"], bilan["bien_places"], bilan["part_bien_places"]) == (5, 4, 0.8)
    metriques = conn.execute(
        "SELECT metriques FROM runs WHERE run_id = %s", (run["run_id"],)
    ).fetchone()["metriques"]
    assert metriques["relecture_bien_places"] == 0.8
    assert conn.execute("SELECT DISTINCT par_qui FROM relectures").fetchone()["par_qui"] == "Kevin"


def test_cli_relire(conn, url_bdd, monkeypatch, capsys):
    inserer(conn)
    run = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT)
    reponses = iter(["o", "", "n", "mal placé", "p", "o", ""])
    monkeypatch.setattr("builtins.input", lambda _invite: next(reponses))

    code = main(["--database-url", url_bdd, "relire", "--par", "Kevin", "--run", run["run_id"],
                 "--taille", "4", "--graine", "3"])  # fmt: skip

    assert code == 0
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["relus"] == 3  # un passé


# --- Le jeu de référence de la CI -----------------------------------------------------------


def test_reference_exportee_puis_evaluee_sans_base(conn, tmp_path):
    inserer(conn)
    run = lancer_run(conn, CONFIG, EncodeurHachage(), maintenant=MAINTENANT)
    evaluer_run(conn, run["run_id"], {**EVALUATION, "seuils": {"nb_articles_min": 1}})
    fichier = tmp_path / "reference.json.gz"

    resume = exporter(conn, EncodeurHachage(), fichier)
    reference = charger_reference(fichier)

    assert (resume["run_id"], resume["nb_articles"]) == (run["run_id"], 14)
    assert "resume" not in reference["articles"][0]  # pas d'extraits dans le dépôt public
    resultat = evaluer_reference(reference, CONFIG, EVALUATION)
    assert resultat["metriques"]["nb_themes"] == run["metriques"]["nb_themes"]
    assert resultat["verdict"] == ACCEPTE
    autre_modele = {**CONFIG, "embeddings": {**CONFIG["embeddings"], "revision": "v2"}}
    with pytest.raises(ModeleDifferent):
        evaluer_reference(reference, autre_modele, EVALUATION)


def test_cli_evaluer_reference_du_depot(monkeypatch, tmp_path):
    """Ce que fait la CI : les paramètres du dépôt sur la référence du dépôt, sans base."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "resume.md"))
    reference = RACINE / "data" / "evaluation" / "reference.json.gz"

    code = main(["evaluer", "--reference", str(reference)])

    assert code in (0, RECALE)
    assert "Évaluation du regroupement" in (tmp_path / "resume.md").read_text()
