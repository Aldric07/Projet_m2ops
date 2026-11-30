"""Stockage brut : un fichier par item, jamais de doublon, écriture sûre."""

import json

from gazette.stockage import chemin_item, ecrire_items, slug


def item(source: str, id_: str, titre: str = "é") -> dict:
    return {"id": id_, "source": source, "titre": titre}


def test_ecrit_puis_ignore(tmp_path):
    items = [item("La Croix", "a1"), item("La Croix", "b2")]

    assert ecrire_items(items, tmp_path) == (2, 0)
    assert ecrire_items(items, tmp_path) == (0, 2)
    assert sorted(p.name for p in (tmp_path / "la-croix").iterdir()) == ["a1.json", "b2.json"]


def test_meme_item_deux_fois_dans_la_meme_liste(tmp_path):
    assert ecrire_items([item("A", "x"), item("A", "x")], tmp_path) == (1, 1)


def test_un_item_deja_ecrit_n_est_pas_ecrase(tmp_path):
    ecrire_items([item("A", "x", titre="premier")], tmp_path)
    ecrire_items([item("A", "x", titre="second")], tmp_path)

    relu = json.loads(chemin_item(tmp_path, item("A", "x")).read_text(encoding="utf-8"))
    assert relu["titre"] == "premier"


def test_contenu_relu_identique_et_chemin(tmp_path):
    original = item("L'Humanité", "c3", titre="Élections : « le débat »")
    ecrire_items([original], tmp_path)

    chemin = chemin_item(tmp_path, original)
    assert chemin == tmp_path / "l-humanite" / "c3.json"
    assert json.loads(chemin.read_text(encoding="utf-8")) == original
    # Accents lisibles dans le fichier (ensure_ascii=False), pas de É.
    assert "Élections" in chemin.read_text(encoding="utf-8")


def test_aucun_fichier_temporaire_ne_reste(tmp_path):
    ecrire_items([item("A", "x"), item("A", "x"), item("A", "y")], tmp_path)

    assert not list(tmp_path.rglob(".tmp-*"))


def test_slug():
    assert slug("Dernières Nouvelles d'Alsace") == "dernieres-nouvelles-d-alsace"
    assert slug("La Dépêche du Midi") == "la-depeche-du-midi"
