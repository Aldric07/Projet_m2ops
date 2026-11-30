"""Normalisation des items : une fonction pure par transformation (TD 4).

Chaque fonction prend un texte (ou une date) et renvoie le résultat, sans effet de bord ;
chacune a son test dans tests/test_normalisation.py. `normaliser_item` les enchaîne.
"""

from __future__ import annotations

import html
import re
import unicodedata
from datetime import UTC, datetime

RESUME_MAX = 300

_BALISE = re.compile(r"<[^>]+>")
_ESPACES = re.compile(r"\s+")
# Traces typiques d'un texte UTF-8 relu en Latin-1 / Windows-1252 : « Ã© », « Ã¨ », « â€™ »…
_MOJIBAKE = re.compile(r"Ã[\x80-\xbf©¨ª«®´¹¢§ ]|â€|Â[\xa0-\xbf ]")
# Préfixe « Lieu. » ou « Rubrique. » des titres du groupe EBRA : « Villeurbanne. Un million… »
_PREFIXE_TITRE = re.compile(r"^[A-ZÀ-Ý][\w'’ -]{1,40}\.\s+(?=\S)")
_NON_MOT = re.compile(r"[^\w\s]")


def retirer_html(texte: str) -> str:
    """Retire les balises HTML : « <p>Un <b>chapeau</b></p> » → « Un chapeau »."""
    return _BALISE.sub(" ", texte or "")


def decoder_entites(texte: str) -> str:
    """Décode les entités HTML : « &amp; », « &nbsp; », « &#8217; » → « & », espace, « ’ »."""
    return html.unescape(texte or "")


def normaliser_espaces(texte: str) -> str:
    """Remplace toute suite d'espaces, tabulations, retours à la ligne par une espace ; rogne."""
    return _ESPACES.sub(" ", (texte or "").replace("\xa0", " ")).strip()


def reparer_encodage(texte: str) -> str:
    """Répare un texte UTF-8 mal décodé : « Ã©lection » → « élection », « lâ€™Ã©tÃ© » → « l’été ».

    Ne touche qu'aux textes qui en portent les traces ; si la réparation échoue, le texte
    est rendu tel quel.
    """
    if not texte or not _MOJIBAKE.search(texte):
        return texte or ""
    for codage in ("cp1252", "latin-1"):
        try:
            return texte.encode(codage).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return texte


def borner(texte: str, limite: int = RESUME_MAX) -> str:
    """Coupe le texte à `limite` caractères au plus, sur une fin de mot, avec « … »."""
    if len(texte) <= limite:
        return texte
    coupe = texte[: limite - 1].rsplit(" ", 1)[0]
    return coupe.rstrip(" ,;:.") + "…"


def nettoyer_texte(brut: str) -> str:
    """Encodage réparé, HTML retiré, entités décodées, espaces normalisés."""
    return normaliser_espaces(decoder_entites(retirer_html(reparer_encodage(brut))))


def date_utc(valeur: str | datetime | None) -> datetime | None:
    """Date ISO 8601 (ou datetime) convertie en UTC ; une date sans fuseau est supposée UTC."""
    if valeur is None or valeur == "":
        return None
    date = valeur if isinstance(valeur, datetime) else datetime.fromisoformat(valeur)
    if date.tzinfo is None:
        date = date.replace(tzinfo=UTC)
    return date.astimezone(UTC)


def titre_normalise(titre: str) -> str:
    """Forme de comparaison d'un titre, pour repérer les doublons.

    Sans préfixe « Lieu. », en minuscules, sans accents ni ponctuation, espaces normalisés :
    « Villeurbanne. L’heure est grave ! » → « l heure est grave ».
    """
    texte = _PREFIXE_TITRE.sub("", normaliser_espaces(titre))
    # Ponctuation remplacée AVANT de retirer les accents : sinon l'apostrophe typographique
    # « ’ » disparaît et colle les mots (« l’heure » → « lheure », alors que « l'heure » →
    # « l heure ») : deux titres identiques ne seraient plus reconnus comme doublons.
    sans_ponctuation = _NON_MOT.sub(" ", texte.lower())
    sans_accents = unicodedata.normalize("NFKD", sans_ponctuation).encode("ascii", "ignore")
    return normaliser_espaces(sans_accents.decode())


def mots(titre: str) -> frozenset[str]:
    """Ensemble des mots d'un titre normalisé, pour l'indice de Jaccard."""
    return frozenset(titre_normalise(titre).split())


def normaliser_item(item: dict) -> dict:
    """Item brut → item normalisé (titre et résumé nettoyés, résumé borné, date en UTC)."""
    return {
        **item,
        "titre": nettoyer_texte(item.get("titre", "")),
        "resume": borner(nettoyer_texte(item.get("resume", ""))),
        "publie_le": date_utc(item.get("publie_le")),
        "recupere_le": date_utc(item.get("recupere_le")),
    }
