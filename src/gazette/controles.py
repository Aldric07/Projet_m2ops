"""Contrôles de qualité (TD 4) : des faits vérifiés sur les VRAIES données après chaque passage.

Ce ne sont pas des tests de code (ceux-là tournent en CI sur des fixtures) : ce sont des
assertions sur le contenu de la base, à l'exploitation. Assertions maison en SQL plutôt qu'un
outil dédié (Great Expectations, Soda) : six faits simples, lisibles, sans dépendance lourde.

Après chaque passage :
- chaque fait est vérifié et son résultat écrit dans la table `controles` ;
- ses chiffres sont publiés dans la table `metriques` (lue par la supervision au TD 8) ;
- quand un fait DEVIENT faux, une alerte part par mail aux membres de l'équipe, et vers un
  webhook Discord ou Slack s'il est configuré ;
  quand il redevient vrai, un message « rétabli » part aussi. Tant qu'il reste faux, on ne
  répète pas l'alerte toutes les 30 minutes, mais la tâche Airflow reste rouge.
"""

from __future__ import annotations

import json
import logging
import os
import smtplib
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import psycopg

from gazette.journal import evenement
from gazette.regles import Regles


@dataclass(frozen=True)
class Fait:
    nom: str
    ok: bool
    valeur: float
    seuil: float
    message: str


def _seuils(regles: Regles) -> dict:
    seuils = dict(regles.controles)
    # Permet de forcer un seuil sans toucher au fichier, par ex. pour déclencher l'alerte en vrai.
    if os.environ.get("GAZETTE_TAUX_REJET_MAX"):
        seuils["taux_rejet_source_max"] = float(os.environ["GAZETTE_TAUX_REJET_MAX"])
    return seuils


def verifier(conn: psycopg.Connection, regles: Regles, maintenant: datetime) -> list[Fait]:
    """Vérifie les faits sur les données réelles et renvoie leurs résultats."""
    s = _seuils(regles)
    p = regles.parametres
    depuis = maintenant - timedelta(hours=s["fenetre_heures"])
    un = conn.execute
    faits = []

    n = un(
        "SELECT count(*) AS n FROM articles_propres WHERE publie_le > traite_le + %s",
        (timedelta(minutes=p["tolerance_futur_minutes"]),),
    ).fetchone()["n"]
    faits.append(
        Fait("aucune_date_future", n == 0, n, 0, f"{n} article(s) propre(s) daté(s) dans le futur")
    )

    n = un(
        r"SELECT count(*) AS n FROM articles_propres"
        r" WHERE char_length(btrim(titre)) < %s OR titre ~ '\$|\{\{|\}\}'",
        (p["titre_longueur_min"],),
    ).fetchone()["n"]
    faits.append(
        Fait("aucun_titre_vide", n == 0, n, 0, f"{n} article(s) propre(s) sans titre lisible")
    )

    n = un(
        "SELECT count(*) AS n FROM articles_propres"
        " WHERE titre ~ '(Ã[\u0080-¿©¨ª«®´]|â€)' OR resume ~ '(Ã[\u0080-¿©¨ª«®´]|â€)'"
    ).fetchone()["n"]
    faits.append(
        Fait(
            "aucun_encodage_casse",
            n == 0,
            n,
            0,
            f"{n} article(s) propre(s) avec un encodage cassé (Ã©, â€™…)",
        )
    )

    taux = un(
        """
        SELECT source, sum(rejete)::float / count(*) AS taux, count(*) AS entres FROM (
            SELECT source, 0 AS rejete FROM articles_propres WHERE traite_le >= %(d)s
            UNION ALL SELECT source, 1 FROM rejets WHERE traite_le >= %(d)s
        ) t GROUP BY source HAVING count(*) >= %(min)s ORDER BY taux DESC
        """,
        {"d": depuis, "min": s["entres_min_pour_taux"]},
    ).fetchall()
    trop = [r for r in taux if r["taux"] > s["taux_rejet_source_max"]]
    pire = taux[0]["taux"] if taux else 0.0
    message = (
        f"sources au-dessus du seuil de rejet ({s['taux_rejet_source_max']:.0%}) : "
        + ", ".join(f"{r['source']} ({r['taux']:.0%} de {r['entres']})" for r in trop)
        if trop
        else f"taux de rejet maximal {pire:.0%}" + (f" ({taux[0]['source']})" if taux else "")
    )
    faits.append(Fait("taux_rejet_source", not trop, pire, s["taux_rejet_source_max"], message))

    derniere = un("SELECT max(derniere_reussite) AS d FROM sources WHERE actif").fetchone()["d"]
    retard = (maintenant - derniere).total_seconds() / 60 if derniere else float("inf")
    faits.append(
        Fait(
            "collecte_recente",
            retard <= s["collecte_retard_max_minutes"],
            retard if derniere else -1,
            s["collecte_retard_max_minutes"],
            f"dernière collecte réussie il y a {retard:.0f} min"
            if derniere
            else "aucune collecte réussie",
        )
    )

    n = un(
        "SELECT count(*) AS n FROM articles_propres WHERE publie_le >= %s", (depuis,)
    ).fetchone()["n"]
    faits.append(
        Fait(
            "articles_recents",
            n >= s["articles_recents_min"],
            n,
            s["articles_recents_min"],
            f"{n} article(s) propre(s) publié(s) dans les dernières {s['fenetre_heures']} h",
        )
    )
    return faits


def _etat_precedent(conn: psycopg.Connection, fait: str) -> bool | None:
    ligne = conn.execute(
        "SELECT ok FROM controles WHERE fait = %s ORDER BY verifie_le DESC, id DESC LIMIT 1",
        (fait,),
    ).fetchone()
    return None if ligne is None else ligne["ok"]


def envoyer_alerte(url: str, message: str) -> bool:
    """POST JSON vers un webhook Discord (`content`) ou Slack (`text`). Renvoie True si envoyé."""
    corps = json.dumps({"content": message[:1900], "text": message[:1900]}).encode()
    requete = urllib.request.Request(
        url,
        data=corps,
        headers={"Content-Type": "application/json", "User-Agent": "LaGazetteBot/0.3"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(requete, timeout=10) as r:
            return 200 <= r.status < 300
    except OSError as e:  # une alerte qui ne part pas ne doit pas masquer le problème
        evenement(logging.ERROR, "alerte_non_envoyee", erreur=repr(e))
        return False


def envoyer_mail(message: str, config: dict) -> bool:
    """Envoie l'alerte par mail (SMTP avec STARTTLS). Renvoie True si le mail est parti.

    `config` : destinataires, hote, port, utilisateur, mot_de_passe, expediteur
    (cf. configuration_mail). Avec Gmail : smtp.gmail.com, port 587, et un « mot de passe
    d'application » du compte d'envoi (jamais le vrai mot de passe).
    """
    mail = EmailMessage()
    mail["Subject"] = "[La gazette] Alerte contrôle qualité"
    mail["From"] = config["expediteur"]
    mail["To"] = ", ".join(config["destinataires"])
    mail.set_content(message.replace("**", ""))
    try:
        with smtplib.SMTP(config["hote"], config["port"], timeout=15) as smtp:
            smtp.starttls()
            smtp.login(config["utilisateur"], config["mot_de_passe"])
            smtp.send_message(mail)
        return True
    except (OSError, smtplib.SMTPException) as e:  # une alerte qui ne part pas ne masque rien
        evenement(logging.ERROR, "mail_non_envoye", erreur=repr(e))
        return False


def configuration_mail() -> dict | None:
    """Configuration du mail d'alerte, lue dans l'environnement (fichier .env, jamais commité).

    None si aucun destinataire ou aucun compte d'envoi n'est configuré.
    """
    destinataires = [a.strip() for a in os.environ.get("ALERTE_MAIL_A", "").split(",") if a.strip()]
    utilisateur = os.environ.get("ALERTE_SMTP_UTILISATEUR", "")
    if not destinataires or not utilisateur:
        return None
    return {
        "destinataires": destinataires,
        "hote": os.environ.get("ALERTE_SMTP_HOTE", "smtp.gmail.com"),
        "port": int(os.environ.get("ALERTE_SMTP_PORT", "587")),
        "utilisateur": utilisateur,
        "mot_de_passe": os.environ.get("ALERTE_SMTP_MOT_DE_PASSE", ""),
        "expediteur": os.environ.get("ALERTE_MAIL_DE", utilisateur),
    }


def publier_metriques(conn: psycopg.Connection, quand: datetime, mesures: list[tuple]) -> None:
    """Écrit des métriques (nom, valeur, étiquettes) dans la table `metriques`."""
    with conn.transaction():
        for nom, valeur, etiquettes in mesures:
            conn.execute(
                "INSERT INTO metriques (mesure_le, nom, valeur, etiquettes)"
                " VALUES (%s, %s, %s, %s)",
                (quand, nom, float(valeur), json.dumps(etiquettes, ensure_ascii=False)),
            )


def metriques_nettoyage(compteurs: dict) -> list[tuple]:
    """Les chiffres d'un passage de nettoyage, sous forme de métriques."""
    mesures = [
        (f"nettoyage_{cle}", compteurs[cle], {})
        for cle in ("entres", "gardes", "rejetes", "illisibles", "duree_ms")
    ]
    mesures += [("nettoyage_rejets", n, {"regle": r}) for r, n in compteurs["par_regle"].items()]
    for source, c in compteurs["par_source"].items():
        mesures.append(("nettoyage_entres_source", c["entres"], {"source": source}))
        mesures.append(("nettoyage_rejets_source", c["rejetes"], {"source": source}))
    return mesures


def controler(
    conn: psycopg.Connection,
    regles: Regles | None = None,
    maintenant: datetime | None = None,
    webhook: str | None = None,
    mail: dict | None = None,
) -> dict:
    """Vérifie les faits, publie métriques et résultats, alerte au changement d'état."""
    regles = regles or Regles()
    maintenant = maintenant or datetime.now(UTC)
    webhook = webhook if webhook is not None else os.environ.get("ALERTE_WEBHOOK_URL", "")
    mail = mail if mail is not None else configuration_mail()

    faits = verifier(conn, regles, maintenant)
    precedents = {f.nom: _etat_precedent(conn, f.nom) for f in faits}

    with conn.transaction():
        for f in faits:
            conn.execute(
                "INSERT INTO controles (verifie_le, fait, ok, valeur, seuil, message)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (maintenant, f.nom, f.ok, f.valeur, f.seuil, f.message),
            )
    publier_metriques(
        conn, maintenant, [(f"controle_{f.nom}", f.valeur, {"ok": f.ok}) for f in faits]
    )

    devenus_faux = [f for f in faits if not f.ok and precedents[f.nom] is not False]
    retablis = [f for f in faits if f.ok and precedents[f.nom] is False]
    lignes = [f"🔴 **{f.nom}** : {f.message} (seuil {f.seuil:g})" for f in devenus_faux]
    lignes += [f"🟢 **{f.nom}** rétabli : {f.message}" for f in retablis]
    alerte_envoyee = False
    if lignes:
        message = "**La gazette — contrôle qualité**\n" + "\n".join(lignes)
        evenement(
            logging.ERROR if devenus_faux else logging.INFO, "alerte_qualite", message=message
        )
        if mail:
            alerte_envoyee = envoyer_mail(message, mail) or alerte_envoyee
        if webhook:
            alerte_envoyee = envoyer_alerte(webhook, message) or alerte_envoyee

    for f in faits:
        evenement(logging.INFO if f.ok else logging.ERROR, "controle", fait=f.nom, ok=f.ok,
                  valeur=f.valeur, seuil=f.seuil, message=f.message)  # fmt: skip
    resultat = {
        "faits": {f.nom: f.ok for f in faits},
        "faux": [f.nom for f in faits if not f.ok],
        "alerte": [f.nom for f in devenus_faux] + [f"{f.nom} (rétabli)" for f in retablis],
        "alerte_envoyee": alerte_envoyee,
    }
    evenement(logging.INFO, "controles_termines", **resultat)
    return resultat
