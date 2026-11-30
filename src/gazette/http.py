"""Téléchargement poli d'un flux : User-Agent, en-têtes conditionnels, timeout, taille maximale.

Les erreurs sont classées en deux familles, utilisées par le collecteur :
- ErreurTransitoire : passagère (503, timeout…), elle vaut la peine d'être réessayée ;
- ErreurPermanente : ne se corrigera pas en réessayant (404, 403…).
"""

from __future__ import annotations

import http.client
import urllib.error
import urllib.request
from dataclasses import dataclass

USER_AGENT = "LaGazetteBot/0.2 (projet etudiant M2Ops; +https://github.com/Aldric07/Projet_m2ops)"
ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.5"
TIMEOUT_S = 20
TAILLE_MAX = 5 * 1024 * 1024  # 5 Mo : un flux de presse en fait quelques centaines de Ko

# Codes qui valent la peine d'être réessayés : surcharge ou panne passagère du serveur.
CODES_TRANSITOIRES = {408, 425, 429, 500, 502, 503, 504}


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
    """Erreur passagère (503, timeout, connexion refusée…)."""


class ErreurPermanente(ErreurTelechargement):
    """Erreur qui ne se corrigera pas en réessayant (404, 403, flux trop gros…)."""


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
            raise ErreurTransitoire(f"HTTP {e.code}", e.code) from e
        raise ErreurPermanente(f"HTTP {e.code}", e.code) from e
    except (
        urllib.error.URLError,
        TimeoutError,
        ConnectionError,
        http.client.HTTPException,
    ) as e:
        raise ErreurTransitoire(f"{type(e).__name__}: {e}") from e
