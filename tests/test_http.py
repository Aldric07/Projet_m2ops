"""Reprise sur erreur : attente croissante, Retry-After, abandon, erreurs permanentes.

Ces tests n'attendent jamais vraiment : `dormir` est remplacé par une liste qui note
les attentes demandées.
"""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from gazette.http import (
    ErreurPermanente,
    ErreurTransitoire,
    Reponse,
    avec_reprises,
    lire_retry_after,
    telecharger,
)

OK = Reponse(200, b"", None, None)


def appels(*resultats):
    """Une fausse fonction de téléchargement : renvoie ou lève les résultats dans l'ordre."""
    file = list(resultats)
    compteur = {"appels": 0}

    def fonction():
        compteur["appels"] += 1
        resultat = file.pop(0)
        if isinstance(resultat, Exception):
            raise resultat
        return resultat

    fonction.compteur = compteur
    return fonction


def test_attente_croissante_puis_succes():
    attentes = []
    f = appels(ErreurTransitoire("HTTP 503"), ErreurTransitoire("HTTP 503"), OK)

    assert avec_reprises(f, tentatives=3, delai=2.0, dormir=attentes.append) is OK
    assert attentes == [2.0, 4.0]
    assert f.compteur["appels"] == 3


def test_succes_du_premier_coup_sans_attente():
    attentes = []

    assert avec_reprises(appels(OK), dormir=attentes.append) is OK
    assert attentes == []


def test_abandon_apres_toutes_les_tentatives():
    attentes = []
    f = appels(*[ErreurTransitoire("HTTP 503")] * 3)

    with pytest.raises(ErreurTransitoire):
        avec_reprises(f, tentatives=3, dormir=attentes.append)
    assert f.compteur["appels"] == 3
    assert len(attentes) == 2  # pas d'attente inutile après le dernier essai


def test_retry_after_respecte_et_plafonne():
    attentes = []
    f = appels(
        ErreurTransitoire("HTTP 429", 429, attente=5),
        ErreurTransitoire("HTTP 429", 429, attente=999),
        OK,
    )

    avec_reprises(f, tentatives=3, dormir=attentes.append)
    assert attentes == [5, 60.0]


def test_erreur_permanente_pas_reessayee():
    attentes = []
    f = appels(ErreurPermanente("HTTP 404", 404), OK)

    with pytest.raises(ErreurPermanente):
        avec_reprises(f, tentatives=3, dormir=attentes.append)
    assert (f.compteur["appels"], attentes) == (1, [])


@pytest.mark.parametrize(
    ("valeur", "attendu"),
    [
        (None, None),
        ("", None),
        ("120", 120.0),
        (" 7 ", 7.0),
        ("n'importe quoi", None),
    ],
)
def test_lire_retry_after(valeur, attendu):
    assert lire_retry_after(valeur) == attendu


def test_lire_retry_after_date_http():
    dans_30_s = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)

    assert 25 <= lire_retry_after(dans_30_s) <= 30


def test_lire_retry_after_date_passee():
    hier = format_datetime(datetime.now(UTC) - timedelta(days=1), usegmt=True)

    assert lire_retry_after(hier) == 0.0


# --- telecharger, sur une vraie réponse HTTP (faux serveur local, sans base de données) ---


def test_503_avec_retry_after_devient_erreur_transitoire(serveur):
    serveur.routes["/occupe"] = lambda _e: (503, {"Retry-After": "7"}, b"")

    with pytest.raises(ErreurTransitoire) as erreur:
        telecharger(f"{serveur.url}/occupe")
    assert (erreur.value.statut, erreur.value.attente) == (503, 7.0)


def test_404_devient_erreur_permanente(serveur):
    serveur.routes["/disparu"] = lambda _e: (404, {}, b"")

    with pytest.raises(ErreurPermanente) as erreur:
        telecharger(f"{serveur.url}/disparu")
    assert erreur.value.statut == 404


def test_connexion_refusee_devient_erreur_transitoire():
    with pytest.raises(ErreurTransitoire):
        telecharger("http://127.0.0.1:9/rss", timeout=2)  # port 9 : personne n'écoute
