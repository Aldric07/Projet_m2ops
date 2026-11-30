"""Téléchargement poli d'un flux : User-Agent, en-têtes conditionnels, timeout, taille maximale.

Les erreurs sont classées en deux familles, utilisées par le collecteur :
- ErreurTransitoire : passagère (503, timeout…), elle vaut la peine d'être réessayée ;
- ErreurPermanente : ne se corrigera pas en réessayant (404, 403…).

`avec_reprises` réessaie une erreur transitoire en attendant de plus en plus longtemps
(2 s, puis 4 s…), ou le temps demandé par le serveur dans l'en-tête Retry-After.
"""

from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime

USER_AGENT = "LaGazetteBot/0.2 (projet etudiant M2Ops; +https://github.com/Aldric07/Projet_m2ops)"
ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5"
TIMEOUT_S = 20
TAILLE_MAX = 5 * 1024 * 1024  # 5 Mo : un flux de presse en fait quelques centaines de Ko

# Codes qui valent la peine d'être réessayés : surcharge ou panne passagère du serveur.
CODES_TRANSITOIRES = {408, 425, 429, 500, 502, 503, 504}

TENTATIVES = 3  # 1 essai + 2 reprises
DELAI_INITIAL_S = 2.0  # attentes : 2 s, puis 4 s
ATTENTE_MAX_S = 60.0  # plafond, même si le serveur demande plus (Retry-After)


@dataclass(frozen=True)
class Reponse:
    statut: int
    contenu: bytes
    etag: str | None
    last_modified: str | None


class ErreurTelechargement(Exception):
    def __init__(self, message: str, statut: int | None = None):
        super().__init__(message)
        self.statut = statut


class ErreurTransitoire(ErreurTelechargement):
    """Erreur passagère (503, timeout, connexion refusée…).

    `attente` : secondes demandées par le serveur (en-tête Retry-After), ou None.
    """

    def __init__(self, message: str, statut: int | None = None, attente: float | None = None):
        super().__init__(message, statut)
        self.attente = attente


class ErreurPermanente(ErreurTelechargement):
    """Erreur qui ne se corrigera pas en réessayant (404, 403, flux trop gros…)."""


def lire_retry_after(valeur: str | None) -> float | None:
    """Secondes à attendre selon l'en-tête Retry-After : « 120 » ou une date HTTP. None sinon."""
    if not valeur:
        return None
    valeur = valeur.strip()
    if valeur.isdigit():
        return float(valeur)
    try:
        return max(0.0, parsedate_to_datetime(valeur).timestamp() - time.time())
    except (TypeError, ValueError):
        return None  # valeur illisible : on se rabat sur l'attente croissante


def telecharger(
    url: str,
    etag: str | None = None,
    last_modified: str | None = None,
    timeout: float = TIMEOUT_S,
) -> Reponse:
    """Télécharge un flux. Une réponse 304 (« rien de nouveau ») n'est pas une erreur."""
    entetes = {"User-Agent": USER_AGENT, "Accept": ACCEPT}
    if etag:
        entetes["If-None-Match"] = etag
    if last_modified:
        entetes["If-Modified-Since"] = last_modified

    requete = urllib.request.Request(url, headers=entetes)
    try:
        with urllib.request.urlopen(requete, timeout=timeout) as r:
            contenu = r.read(TAILLE_MAX + 1)
            if len(contenu) > TAILLE_MAX:
                raise ErreurPermanente(f"flux trop gros (> {TAILLE_MAX} octets)", r.status)
            return Reponse(r.status, contenu, r.headers.get("ETag"), r.headers.get("Last-Modified"))
    except urllib.error.HTTPError as e:
        if e.code == 304:
            # Rien de nouveau : on garde les validateurs connus si le serveur ne les renvoie pas.
            return Reponse(
                304,
                b"",
                e.headers.get("ETag") or etag,
                e.headers.get("Last-Modified") or last_modified,
            )
        if e.code in CODES_TRANSITOIRES:
            attente = lire_retry_after(e.headers.get("Retry-After"))
            raise ErreurTransitoire(f"HTTP {e.code}", e.code, attente) from e
        raise ErreurPermanente(f"HTTP {e.code}", e.code) from e
    except (
        urllib.error.URLError,
        TimeoutError,
        ConnectionError,
        http.client.HTTPException,
    ) as e:
        raise ErreurTransitoire(f"{type(e).__name__}: {e}") from e


def avec_reprises(
    fonction: Callable[[], Reponse],
    tentatives: int = TENTATIVES,
    delai: float = DELAI_INITIAL_S,
    dormir: Callable[[float], None] = time.sleep,
) -> Reponse:
    """Appelle `fonction` et la réessaie sur erreur transitoire.

    Attente entre deux essais : celle demandée par le serveur (Retry-After) si elle existe,
    sinon delai, 2 × delai, 4 × delai… ; toujours plafonnée à ATTENTE_MAX_S.
    Une erreur permanente remonte tout de suite ; après la dernière tentative, l'erreur
    transitoire remonte aussi.

    `dormir` est un paramètre pour que les tests puissent remplacer l'attente réelle.
    """
    for essai in range(1, tentatives + 1):
        try:
            return fonction()
        except ErreurTransitoire as e:
            if essai == tentatives:
                raise
            attente = e.attente if e.attente is not None else delai * 2 ** (essai - 1)
            dormir(min(attente, ATTENTE_MAX_S))
    raise ValueError("tentatives doit valoir au moins 1")
