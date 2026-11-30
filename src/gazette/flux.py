"""Lecture d'un flux RSS 2.0 ou Atom et transformation en items bruts (format de articles_bruts/).

`feedparser` unifie les deux formats (pubDate/updated, description/summary, guid/id),
les dates et les encodages. On ne garde que ce que la note de cadrage autorise :
titre, extrait, lien, date, rubrique. Jamais le texte intégral, l'auteur ni les images.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser

# Réexportés pour compatibilité : la normalisation vit désormais dans gazette.normalisation.
from gazette.normalisation import RESUME_MAX, nettoyer_texte  # noqa: F401
from gazette.normalisation import borner as tronquer

PAYLOAD_RESUME_MAX = 2000

# Champs du flux recopiés tels quels dans `payload` (liste blanche). Tout le reste est écarté,
# en particulier content / content:encoded / body (texte intégral), author / dc:creator
# (donnée personnelle), media:* et enclosure (images), comments.
_CHAMPS_PAYLOAD = ("title", "link", "id", "published", "updated", "summary")

# Paramètres de suivi retirés des liens : sans eux, un même article garde toujours le même lien.
_PARAMS_SUIVI = ("utm_", "at_", "xtor", "fbclid", "gclid")


class FluxIllisible(Exception):
    """Le contenu reçu n'est pas un flux RSS/Atom exploitable (page HTML d'erreur, anti-robots…)."""


def normaliser_lien(lien: str) -> str:
    """Lien canonique pour dédoublonner.

    Schéma et domaine en minuscules, sans fragment (#…) ni paramètres de suivi (xtor, utm_…).
    Les autres paramètres (ex. ?id=7) sont conservés : ils peuvent désigner l'article.
    """
    parties = urlsplit(lien.strip())
    requete = [
        (cle, valeur)
        for cle, valeur in parse_qsl(parties.query, keep_blank_values=True)
        if not cle.lower().startswith(_PARAMS_SUIVI)
    ]
    return urlunsplit(
        (parties.scheme.lower(), parties.netloc.lower(), parties.path, urlencode(requete), "")
    )


def identifiant(source: str, lien: str) -> str:
    """Identifiant stable d'un item : empreinte de la clé naturelle (source, lien normalisé)."""
    return hashlib.sha256(f"{source}\n{lien}".encode()).hexdigest()[:32]


def _champ(entree: feedparser.FeedParserDict, cle: str):
    """Lecture directe d'un champ.

    `entree.get("updated…")` déclenche un avertissement de feedparser quand le champ manque
    (il le remplace en douce par `published`) : on lit le dictionnaire sous-jacent.
    """
    return dict.get(entree, cle)


def _date_utc(entree: feedparser.FeedParserDict) -> str | None:
    date = _champ(entree, "published_parsed") or _champ(entree, "updated_parsed")
    if not date:
        return None
    # feedparser renvoie la date déjà convertie en UTC (struct_time).
    return datetime(*date[:6], tzinfo=UTC).isoformat()


def _categories(entree: feedparser.FeedParserDict) -> list[str]:
    return [t["term"] for t in _champ(entree, "tags") or [] if t.get("term")]


def _payload(entree: feedparser.FeedParserDict, format_flux: str) -> dict:
    """Les champs bruts du flux, filtrés par la liste blanche."""
    payload: dict = {"format": format_flux}
    for champ in _CHAMPS_PAYLOAD:
        valeur = _champ(entree, champ)
        if valeur:
            payload[champ] = valeur[:PAYLOAD_RESUME_MAX] if champ == "summary" else valeur
    categories = _categories(entree)
    if categories:
        payload["categories"] = categories
    return payload


def lire_flux(contenu: bytes, source: str, recupere_le: datetime) -> list[dict]:
    """Transforme un flux en items bruts au format de articles_bruts/ (cf. docs/donnees.md).

    Les items sans lien ou sans titre sont ignorés.
    Lève FluxIllisible si le contenu n'est pas un flux RSS/Atom.
    """
    flux = feedparser.parse(contenu)
    # `version` (rss20, atom10…) est absent quand le contenu est vide : on le lit avec .get().
    format_flux = flux.get("version") or ""
    if not flux.entries and (flux.bozo or not format_flux):
        raise FluxIllisible(f"{source} : {flux.get('bozo_exception') or 'aucun item'}")

    items = []
    for entree in flux.entries:
        lien_brut = _champ(entree, "link")
        titre = nettoyer_texte(_champ(entree, "title") or "")
        if not lien_brut or not titre:
            continue
        lien = normaliser_lien(lien_brut)
        categories = _categories(entree)
        items.append(
            {
                "id": identifiant(source, lien),
                "source": source,
                "lien": lien,
                "titre": titre,
                # `summary` vient de <description> (RSS) ou <summary> (Atom) ; on ignore
                # volontairement `content`, qui peut contenir l'article entier.
                "resume": tronquer(nettoyer_texte(_champ(entree, "summary") or "")),
                "publie_le": _date_utc(entree),
                "recupere_le": recupere_le.isoformat(),
                "rubrique": categories[0] if categories else None,
                "payload": _payload(entree, format_flux or "inconnu"),
            }
        )
    return items
