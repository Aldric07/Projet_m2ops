"""Règles d'exclusion : pour chaque règle, un cas écarté et un cas proche qui reste gardé.

Les exemples viennent des vrais items relevés dans docs/qualite.md.
"""

import re
from datetime import UTC, datetime, timedelta

import pytest

from gazette.regles import Dedoublonneur, Regles, jaccard

REGLES = Regles()
COLLECTE = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def item(titre="Un titre d'actualité tout à fait normal", resume="Un résumé.", **autres):
    base = {
        "id": "id-test",
        "source": "Test",
        "lien": "https://exemple.test/societe/article",
        "titre": titre,
        "resume": resume,
        "publie_le": COLLECTE - timedelta(hours=2),
        "recupere_le": COLLECTE,
        "payload": {},
    }
    return {**base, **autres}


def regle_de(it):
    rejet = REGLES.evaluer(it)
    return rejet.regle if rejet else None


# --- Le fichier de règles ----------------------------------------------------------


def test_identifiants_uniques_et_bien_formes():
    ids = REGLES.ids()
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"R\d\d_[a-z_]+", i) for i in ids)


def test_chaque_regle_est_documentee():
    for r in REGLES.liste:
        assert r.description and r.raison and r.exemple, r.id


def test_un_article_normal_est_garde():
    assert REGLES.evaluer(item()) is None


# --- Une règle, un cas écarté et un cas gardé ----------------------------------------


@pytest.mark.parametrize(
    ("ecarte", "garde", "regle"),
    [
        (item(titre="Vidéo. $content.TitleNoTags"), item(), "R01_titre_vide"),
        (item(titre="Court"), item(titre="Un titre assez long"), "R01_titre_vide"),
        (
            item(publie_le=COLLECTE + timedelta(hours=3)),
            item(publie_le=COLLECTE + timedelta(minutes=30)),  # dans la tolérance
            "R02_date_future",
        ),
        (item(publie_le=None), item(), "R03_sans_date"),
        (
            item(publie_le=COLLECTE - timedelta(days=410)),
            item(publie_le=COLLECTE - timedelta(hours=23)),
            "R04_trop_vieux",
        ),
        (
            item(lien="https://www.nicematin.com/guide-conso/rmc-sport-10770"),
            item(lien="https://www.nicematin.com/societe/consommation-10770"),
            "R05_rubrique_exclue",
        ),
        (
            item(payload={"categories": ["Magazine Immobilier", "magazine-immobilier"]}),
            item(payload={"categories": ["Immobilier"]}),
            "R05_rubrique_exclue",
        ),
        (
            item(titre="Publi-reportage : les atouts d'une banque régionale"),
            item(titre="La publication du rapport sur la dette est attendue"),
            "R06_publi",
        ),
        (
            item(resume="Découvrez l'intégrale (réservée à nos abonnés) de « Ça Ira ! »"),
            item(resume="Les abonnés du TER ont subi des retards ce matin."),
            "R07_autopromo",
        ),
        (
            item(titre="RMC Sport casse son prix à -50 % jusqu'à ce soir"),
            item(titre="Le chômage baisse de 50 000 inscrits en un trimestre"),
            "R08_commercial",
        ),
        (
            item(titre="Horoscope du jour : ce que les astres réservent au Bélier"),
            item(titre="Un astronome lyonnais découvre une nouvelle comète"),
            "R09_horoscope",
        ),
        (
            item(titre="Trois documentaires : notre programme télé et podcast de la semaine"),
            item(titre="Réforme de l'audiovisuel : le programme du gouvernement"),
            "R10_programme_tv",
        ),
        (
            item(titre="La Dépêche du Midi lance son espace jeux : à vos neurones, jouez !"),
            item(titre="Jeux olympiques d'hiver : la France dévoile sa sélection"),
            "R11_jeux",
        ),
        (
            item(titre="Approuvez-vous le projet d'alliance des droites en Espagne ?"),
            item(titre="Espagne : faut-il craindre l'alliance des droites ?"),
            "R12_sondage",
        ),
    ],
)
def test_regle_ecarte_et_garde(ecarte, garde, regle):
    assert regle_de(ecarte) == regle
    assert regle_de(garde) != regle


def test_premiere_regle_qui_s_applique_gagne():
    # Titre cassé ET vieux d'un an : c'est la première règle du fichier qui est retenue.
    it = item(titre="$content", publie_le=COLLECTE - timedelta(days=365))
    assert regle_de(it) == "R01_titre_vide"


def test_le_detail_explique_le_rejet():
    rejet = REGLES.evaluer(item(publie_le=COLLECTE - timedelta(days=410)))
    assert rejet.detail == "publié 410 j avant la collecte"


# --- Doublons ------------------------------------------------------------------------


def dedoublonneur_avec(*gardes):
    d = Dedoublonneur(REGLES.parametres)
    for g in gardes:
        d.garder(g)
    return d


def test_doublon_exact_meme_titre_autre_source():
    progres = item(id="p1", source="Le Progrès", titre="Immobilier. Rénovation : les 5 signaux")
    dauphine = item(id="d1", source="Le Dauphiné", titre="Immobilier. Rénovation : les 5 signaux")

    rejet = dedoublonneur_avec(progres).verifier(dauphine)

    assert rejet.regle == "R13_doublon_exact"
    assert "Le Progrès (p1)" in rejet.detail


def test_doublon_exact_malgre_prefixe_et_apostrophe():
    a = item(id="a", titre="Santé. « L'heure est grave » : des scientifiques alertent")
    b = item(id="b", titre="« L’heure est grave » : des scientifiques alertent")

    assert dedoublonneur_avec(a).verifier(b).regle == "R13_doublon_exact"


def test_doublon_proche_a_deux_mots_pres():
    a = item(id="a", titre="Rima Hassan condamnée à six mois de prison avec sursis pour apologie")
    b = item(id="b", titre="Rima Hassan condamnée à six mois de prison avec sursis, sans peine")

    rejet = dedoublonneur_avec(a).verifier(b)

    assert rejet.regle == "R14_doublon_proche"


def test_meme_sujet_titres_differents_pas_doublon():
    a = item(id="a", titre="Rima Hassan condamnée à six mois de prison avec sursis")
    b = item(id="b", titre="Rima Hassan : son avocat dénonce une décision illisible")

    assert dedoublonneur_avec(a).verifier(b) is None


def test_titres_courts_pas_de_doublon_proche():
    a = item(id="a", titre="Météo du jour en Alsace")
    b = item(id="b", titre="Météo du jour en Lorraine")

    assert dedoublonneur_avec(a).verifier(b) is None  # trop peu de mots pour juger


def test_hors_fenetre_pas_de_doublon_proche():
    a = item(id="a", titre="Le conseil municipal vote le budget de la ville pour 2027")
    b = item(
        id="b",
        titre="Le conseil municipal vote le budget de la ville pour 2027 ce soir",
        publie_le=COLLECTE + timedelta(days=5),
    )

    assert dedoublonneur_avec(a).verifier(b) is None


@pytest.mark.parametrize(
    ("a", "b", "attendu"),
    [({"a", "b"}, {"a", "b"}, 1.0), ({"a", "b"}, {"c"}, 0.0), ({"a", "b", "c"}, {"a", "b"}, 2 / 3)],
)
def test_jaccard(a, b, attendu):
    assert jaccard(frozenset(a), frozenset(b)) == pytest.approx(attendu)
