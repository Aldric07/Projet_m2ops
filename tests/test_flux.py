"""Lecture des flux : format des items, contenu interdit, liens, RSS et Atom."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gazette.flux import (
    RESUME_MAX,
    FluxIllisible,
    identifiant,
    lire_flux,
    nettoyer_texte,
    normaliser_lien,
    tronquer,
)

FIXTURES = Path(__file__).parent / "fixtures"
RECUPERE_LE = datetime(2026, 11, 30, 6, 30, tzinfo=UTC)
CHAMPS = {
    "id",
    "source",
    "lien",
    "titre",
    "resume",
    "publie_le",
    "recupere_le",
    "rubrique",
    "payload",
}


def lire(nom: str, source: str = "Test") -> list[dict]:
    return lire_flux((FIXTURES / nom).read_bytes(), source, RECUPERE_LE)


# --- Format des items -----------------------------------------------------------


def test_rss_la_croix():
    items = lire("lacroix_site.xml", "La Croix")

    assert len(items) == 3
    for item in items:
        assert set(item) == CHAMPS
        assert item["source"] == "La Croix"
        assert item["lien"].startswith("https://www.la-croix.com/")
        assert item["id"] == identifiant("La Croix", item["lien"])
        assert item["publie_le"].startswith("2026-11-13")
        assert item["recupere_le"] == RECUPERE_LE.isoformat()
        assert len(item["resume"]) <= RESUME_MAX
        assert item["payload"]["format"] == "rss20"


def test_atom_encodage_latin1_et_champs_unifies():
    (item,) = lire("atom_latin1.xml")

    assert item["titre"] == "Élections régionales : le débat s'anime"
    assert item["resume"] == "Résumé court, accentué."
    assert item["publie_le"] == "2026-11-30T04:00:00+00:00"  # updated, converti en UTC
    assert item["rubrique"] == "Politique"
    assert item["lien"] == "https://exemple.test/elections?id=42"  # sans utm_ ni fragment
    assert item["payload"]["format"] == "atom10"
    assert item["payload"]["id"] == "urn:exemple:1"


@pytest.mark.parametrize("fixture", ["lacroix_site.xml", "pieges.xml", "atom_latin1.xml"])
def test_jamais_de_texte_integral_auteur_ni_image(fixture):
    brut = json.dumps(lire(fixture), ensure_ascii=False)

    assert "INTEGRAL" not in brut  # content / content:encoded
    assert "Jeanne Journaliste" not in brut  # auteur (dc:creator, author)
    assert "Célestine" not in brut  # dc:creator de La Croix
    assert "i.la-croix.com" not in brut  # enclosure (image)


def test_payload_garde_le_brut_filtre():
    payload = lire("pieges.xml")[0]["payload"]

    assert payload["title"] == "Article avec <b>texte intégral</b> & auteur"  # tel que reçu
    assert payload["published"] == "Fri, 13 Nov 2026 06:00:00 +0100"
    assert payload["categories"] == ["Politique", "France"]
    assert not {"content", "author", "authors", "links", "media_content"} & set(payload)


# --- Les pièges -----------------------------------------------------------------


def test_html_retire_et_premiere_rubrique():
    premier = lire("pieges.xml")[0]

    assert premier["titre"] == "Article avec texte intégral & auteur"
    assert premier["resume"] == "Un chapeau court."
    assert premier["rubrique"] == "Politique"


def test_extrait_long_tronque_et_date_absente():
    second = lire("pieges.xml")[1]

    assert len(second["resume"]) <= RESUME_MAX
    assert second["resume"].endswith("…")
    assert second["publie_le"] is None
    assert second["rubrique"] is None


def test_item_sans_lien_ignore():
    titres = [item["titre"] for item in lire("pieges.xml")]

    assert "Item sans lien : à ignorer" not in titres


@pytest.mark.parametrize(
    "contenu",
    [
        b"<html><body>Erreur 500</body></html>",
        b"<HTML><HEAD><TITLE>Loading</TITLE></HEAD><BODY>Loading</BODY></HTML>",  # anti-robots
        b"",
    ],
)
def test_contenu_qui_n_est_pas_un_flux(contenu):
    with pytest.raises(FluxIllisible):
        lire_flux(contenu, "Test", RECUPERE_LE)


# --- Liens et identifiants ------------------------------------------------------


@pytest.mark.parametrize(
    ("lien", "attendu"),
    [
        ("https://www.lemonde.fr/a.html?xtor=RSS-3208", "https://www.lemonde.fr/a.html"),
        (" HTTPS://Exemple.TEST/a?b=1&utm_medium=rss#x ", "https://exemple.test/a?b=1"),
        ("https://exemple.test/a?id=7", "https://exemple.test/a?id=7"),
    ],
)
def test_normaliser_lien(lien, attendu):
    assert normaliser_lien(lien) == attendu


def test_identifiant_stable_et_propre_a_la_source():
    assert identifiant("A", "https://x/1") == identifiant("A", "https://x/1")
    assert identifiant("A", "https://x/1") != identifiant("B", "https://x/1")
    assert len(identifiant("A", "https://x/1")) == 32


# --- Texte ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texte", "limite", "attendu"),
    [
        ("court", 300, "court"),
        ("un deux trois quatre", 12, "un deux…"),
    ],
)
def test_tronquer(texte, limite, attendu):
    assert tronquer(texte, limite) == attendu


def test_nettoyer_texte():
    assert nettoyer_texte("<p>a&nbsp;&amp;\n  b</p>") == "a & b"
