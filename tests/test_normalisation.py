"""Normalisation : un test par fonction pure."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from gazette.normalisation import (
    borner,
    date_utc,
    decoder_entites,
    mots,
    nettoyer_texte,
    normaliser_espaces,
    normaliser_item,
    reparer_encodage,
    retirer_html,
    titre_normalise,
)


def test_retirer_html():
    assert normaliser_espaces(retirer_html("<p>Un <strong>chapeau</strong> court.</p>")) == (
        "Un chapeau court."
    )


@pytest.mark.parametrize(
    ("texte", "attendu"),
    [("a &amp; b", "a & b"), ("l&#8217;été", "l’été"), ("prix&nbsp;:", "prix\xa0:")],
)
def test_decoder_entites(texte, attendu):
    assert decoder_entites(texte) == attendu


def test_normaliser_espaces():
    assert normaliser_espaces("  a\t\n  b\xa0c  ") == "a b c"


@pytest.mark.parametrize(
    ("texte", "attendu"),
    [
        ("Ã‰lections rÃ©gionales", "Élections régionales"),
        ("lâ€™Ã©tÃ©", "l’été"),
        ("déjà correct", "déjà correct"),  # pas de trace : on ne touche à rien
        ("", ""),
    ],
)
def test_reparer_encodage(texte, attendu):
    assert reparer_encodage(texte) == attendu


@pytest.mark.parametrize(
    ("texte", "limite", "attendu"),
    [("court", 300, "court"), ("un deux trois quatre", 12, "un deux…")],
)
def test_borner(texte, limite, attendu):
    assert borner(texte, limite) == attendu


def test_nettoyer_texte_enchaine_tout():
    assert nettoyer_texte("<p>RÃ©sumÃ©&nbsp;:  <b>court</b></p>") == "Résumé : court"


@pytest.mark.parametrize(
    ("valeur", "attendu"),
    [
        ("2026-11-30T06:00:00+01:00", datetime(2026, 11, 30, 5, 0, tzinfo=UTC)),
        ("2026-11-30T05:00:00", datetime(2026, 11, 30, 5, 0, tzinfo=UTC)),  # sans fuseau : UTC
        (
            datetime(2026, 7, 14, 12, 0, tzinfo=timezone(timedelta(hours=2))),
            datetime(2026, 7, 14, 10, 0, tzinfo=UTC),
        ),
        (None, None),
        ("", None),
    ],
)
def test_date_utc(valeur, attendu):
    assert date_utc(valeur) == attendu


@pytest.mark.parametrize(
    ("titre", "attendu"),
    [
        ("Villeurbanne. L’heure est grave !", "l heure est grave"),
        (
            "Santé. « L'heure est grave » : des scientifiques…",
            "l heure est grave des scientifiques",
        ),
        ("Élections : le débat s'anime", "elections le debat s anime"),
        ("Coupe de France. Quel adversaire ?", "quel adversaire"),
    ],
)
def test_titre_normalise(titre, attendu):
    assert titre_normalise(titre) == attendu


def test_mots():
    assert mots("Le Progrès. La grève, la grève !") == {"la", "greve"}


def test_normaliser_item():
    item = normaliser_item(
        {
            "id": "x",
            "titre": "<b>Titre</b>",
            "resume": "mot " * 200,
            "publie_le": "2026-11-30T06:00:00+01:00",
            "recupere_le": "2026-11-30T06:30:00+00:00",
        }
    )

    assert item["titre"] == "Titre"
    assert len(item["resume"]) <= 300
    assert item["publie_le"] == datetime(2026, 11, 30, 5, 0, tzinfo=UTC)
    assert item["id"] == "x"  # le reste de l'item est conservé
