"""Contrôles de qualité : faits vérifiés sur la base, métriques, alerte au changement d'état."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from gazette.controles import controler, envoyer_alerte, metriques_nettoyage
from gazette.regles import Regles

MAINTENANT = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


@pytest.fixture
def base_saine(conn):
    """Une source collectée il y a 10 min et quelques articles propres récents."""
    conn.execute(
        "INSERT INTO sources (nom, type, url_flux, derniere_reussite)"
        " VALUES ('La Croix', 'PQN', 'https://x', %s)",
        (MAINTENANT - timedelta(minutes=10),),
    )
    for i in range(6):
        propre(conn, f"p{i}", f"Un titre d'actualité numéro {i}")
    return conn


def propre(conn, id_, titre, publie=MAINTENANT - timedelta(hours=1), resume=""):
    conn.execute(
        """
        INSERT INTO articles_propres (id, source, lien, titre, resume, publie_le, recupere_le,
            titre_normalise, fichier_brut, traite_le)
        VALUES (%s, 'La Croix', %s, %s, %s, %s, %s, '', 'x.json', %s)
        """,
        (id_, f"https://x/{id_}", titre, resume, publie, MAINTENANT, MAINTENANT),
    )


def rejet(conn, id_):
    conn.execute(
        "INSERT INTO rejets (id, source, regle, fichier_brut, traite_le)"
        " VALUES (%s, 'La Croix', 'R13_doublon_exact', 'x.json', %s)",
        (id_, MAINTENANT),
    )


def test_base_saine_tous_les_faits_sont_vrais(base_saine):
    resultat = controler(base_saine, maintenant=MAINTENANT, webhook="")

    assert resultat["faux"] == []
    assert set(resultat["faits"]) == {
        "aucune_date_future",
        "aucun_titre_vide",
        "aucun_encodage_casse",
        "taux_rejet_source",
        "collecte_recente",
        "articles_recents",
    }


@pytest.mark.parametrize(
    ("abimer", "fait"),
    [
        (lambda c: propre(c, "f", "Un article venu du futur", MAINTENANT + timedelta(days=1)),
         "aucune_date_future"),
        (lambda c: propre(c, "v", "Vidéo. $content.TitleNoTags"), "aucun_titre_vide"),
        (lambda c: propre(c, "e", "Ã‰lections rÃ©gionales en Bretagne"), "aucun_encodage_casse"),
        (lambda c: [rejet(c, f"r{i}") for i in range(30)], "taux_rejet_source"),
        (lambda c: c.execute("UPDATE sources SET derniere_reussite = derniere_reussite - "
                             "interval '3 hours'"), "collecte_recente"),
        (lambda c: c.execute("UPDATE articles_propres SET publie_le = publie_le - "
                             "interval '3 days'"), "articles_recents"),
    ],
)  # fmt: skip
def test_chaque_fait_peut_devenir_faux(base_saine, abimer, fait):
    abimer(base_saine)

    resultat = controler(base_saine, maintenant=MAINTENANT, webhook="")

    assert resultat["faux"] == [fait]


def test_alerte_envoyee_une_fois_puis_retablie(base_saine, serveur):
    webhook = f"{serveur.url}/webhook"
    for i in range(30):
        rejet(base_saine, f"r{i}")  # 30 rejets pour 6 gardés : 83 % > 80 %

    premier = controler(base_saine, maintenant=MAINTENANT, webhook=webhook)
    second = controler(base_saine, maintenant=MAINTENANT + timedelta(minutes=30), webhook=webhook)
    base_saine.execute("DELETE FROM rejets")
    retabli = controler(base_saine, maintenant=MAINTENANT + timedelta(hours=1), webhook=webhook)

    assert premier["alerte"] == ["taux_rejet_source"] and premier["alerte_envoyee"]
    assert second["alerte"] == []  # toujours faux, mais on ne répète pas l'alerte
    assert second["faux"] == ["taux_rejet_source"]  # … la tâche reste rouge
    assert retabli["alerte"] == ["taux_rejet_source (rétabli)"]
    messages = [json.loads(corps)["content"] for _, corps in serveur.envois]
    assert len(messages) == 2
    assert "🔴 **taux_rejet_source**" in messages[0] and "La Croix (83% de 36)" in messages[0]
    assert "🟢 **taux_rejet_source** rétabli" in messages[1]


def test_seuil_force_par_variable_d_environnement(base_saine, monkeypatch):
    rejet(base_saine, "r1")  # 1 rejet sur 7 : 14 %
    monkeypatch.setenv("GAZETTE_TAUX_REJET_MAX", "0.1")

    assert controler(base_saine, maintenant=MAINTENANT, webhook="")["faux"] == ["taux_rejet_source"]


def test_resultats_et_metriques_enregistres(base_saine):
    controler(base_saine, maintenant=MAINTENANT, webhook="")

    n_controles = base_saine.execute("SELECT count(*) AS n FROM controles").fetchone()["n"]
    metrique = base_saine.execute(
        "SELECT valeur, etiquettes FROM metriques WHERE nom = 'controle_articles_recents'"
    ).fetchone()
    assert n_controles == 6
    assert (metrique["valeur"], metrique["etiquettes"]) == (6, {"ok": True})


def test_webhook_injoignable_ne_plante_pas():
    assert envoyer_alerte("http://127.0.0.1:9/webhook", "test") is False


def test_metriques_nettoyage():
    compteurs = {
        "entres": 10, "gardes": 8, "rejetes": 2, "illisibles": 0, "duree_ms": 5,
        "par_regle": {"R13_doublon_exact": 2},
        "par_source": {"La Croix": {"entres": 10, "rejetes": 2}},
    }  # fmt: skip

    noms = {(n, json.dumps(e)) for n, _, e in metriques_nettoyage(compteurs)}

    assert ("nettoyage_rejets", '{"regle": "R13_doublon_exact"}') in noms
    assert ("nettoyage_rejets_source", '{"source": "La Croix"}') in noms


def test_seuils_dans_le_fichier_de_regles():
    assert Regles().controles["taux_rejet_source_max"] == 0.8


# --- Alerte par mail (le serveur SMTP est remplacé par un faux, rien n'est envoyé) ---------


class FauxSMTP:
    envoyes: list = []

    def __init__(self, hote, port, timeout):
        self.hote, self.port = hote, port

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self):
        self.tls = True

    def login(self, utilisateur, mot_de_passe):
        self.identifiants = (utilisateur, mot_de_passe)

    def send_message(self, mail):
        FauxSMTP.envoyes.append((self.hote, self.port, self.tls, self.identifiants, mail))


MAIL = {
    "destinataires": ["membre1@exemple.test", "membre2@exemple.test"],
    "hote": "smtp.exemple.test",
    "port": 587,
    "utilisateur": "gazette@exemple.test",
    "mot_de_passe": "mot-de-passe-d-application",
    "expediteur": "gazette@exemple.test",
}


def test_alerte_par_mail_aux_deux_destinataires(base_saine, monkeypatch):
    FauxSMTP.envoyes = []
    monkeypatch.setattr("gazette.controles.smtplib.SMTP", FauxSMTP)
    for i in range(30):
        rejet(base_saine, f"r{i}")

    resultat = controler(base_saine, maintenant=MAINTENANT, webhook="", mail=MAIL)

    assert resultat["alerte_envoyee"]
    ((hote, port, tls, identifiants, mail),) = FauxSMTP.envoyes
    assert (hote, port, tls) == ("smtp.exemple.test", 587, True)
    assert identifiants == ("gazette@exemple.test", "mot-de-passe-d-application")
    assert mail["To"] == "membre1@exemple.test, membre2@exemple.test"
    assert mail["Subject"] == "[La gazette] Alerte contrôle qualité"
    assert "taux_rejet_source" in mail.get_content() and "**" not in mail.get_content()


def test_configuration_mail_lue_dans_l_environnement(monkeypatch):
    monkeypatch.setenv("ALERTE_MAIL_A", "a@exemple.test, b@exemple.test")
    monkeypatch.setenv("ALERTE_SMTP_UTILISATEUR", "envoi@exemple.test")
    monkeypatch.setenv("ALERTE_SMTP_MOT_DE_PASSE", "secret")
    from gazette.controles import configuration_mail

    config = configuration_mail()

    assert config["destinataires"] == ["a@exemple.test", "b@exemple.test"]
    assert (config["hote"], config["port"], config["expediteur"]) == (
        "smtp.gmail.com",
        587,
        "envoi@exemple.test",
    )


def test_pas_de_mail_sans_configuration(monkeypatch):
    monkeypatch.delenv("ALERTE_MAIL_A", raising=False)
    from gazette.controles import configuration_mail

    assert configuration_mail() is None
