"""Rapport de qualité quotidien (TD 4) : rapports/qualite-YYYY-MM-DD.md.

Réécrit à chaque passage, il cumule la journée (heure de Paris) depuis les tables
`articles_propres` et `rejets` : combien d'items entrés, gardés, rejetés, par règle et par
source, et les cinq rejets les plus fréquents. Il sert à repérer une règle trop gourmande :
une règle qui pèse lourd dans les rejets, ou une source dont presque tout est rejeté.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from gazette.regles import Regles

PARIS = ZoneInfo("Europe/Paris")
SEUIL_REJET_SOURCE = 0.8  # au-delà, la source est signalée (et le contrôle qualité alerte)


def _bornes(jour: date) -> tuple[datetime, datetime]:
    debut = datetime.combine(jour, time.min, tzinfo=PARIS)
    return debut, debut + timedelta(days=1)


def statistiques(conn: psycopg.Connection, jour: date) -> dict:
    """Chiffres de la journée, lus dans la base (heure de Paris)."""
    debut, fin = _bornes(jour)
    p = (debut, fin)
    gardes = conn.execute(
        "SELECT count(*) AS n FROM articles_propres WHERE traite_le >= %s AND traite_le < %s", p
    ).fetchone()["n"]
    par_regle = conn.execute(
        """
        SELECT regle, count(*) AS n,
               (array_agg(
                   source || ' : « ' || coalesce(titre, '') || ' » — ' || coalesce(detail, '')
                   ORDER BY traite_le DESC
               ))[1] AS exemple
        FROM rejets WHERE traite_le >= %s AND traite_le < %s
        GROUP BY regle ORDER BY n DESC, regle
        """,
        p,
    ).fetchall()
    par_source = conn.execute(
        """
        SELECT source, sum(garde) AS gardes, sum(rejete) AS rejetes FROM (
            SELECT source, 1 AS garde, 0 AS rejete FROM articles_propres
            WHERE traite_le >= %(d)s AND traite_le < %(f)s
            UNION ALL
            SELECT source, 0, 1 FROM rejets WHERE traite_le >= %(d)s AND traite_le < %(f)s
        ) t GROUP BY source ORDER BY source
        """,
        {"d": debut, "f": fin},
    ).fetchall()
    top = conn.execute(
        """
        SELECT regle, source, count(*) AS n FROM rejets
        WHERE traite_le >= %s AND traite_le < %s
        GROUP BY regle, source ORDER BY n DESC, regle, source LIMIT 5
        """,
        p,
    ).fetchall()
    rejetes = sum(r["n"] for r in par_regle)
    return {
        "jour": jour.isoformat(),
        "entres": gardes + rejetes,
        "gardes": gardes,
        "rejetes": rejetes,
        "par_regle": [dict(r) for r in par_regle],
        "par_source": [
            {
                "source": r["source"],
                "entres": int(r["gardes"] + r["rejetes"]),
                "gardes": int(r["gardes"]),
                "rejetes": int(r["rejetes"]),
                "taux_rejet": (r["rejetes"] / (r["gardes"] + r["rejetes"])),
            }
            for r in par_source
        ],
        "top_rejets": [dict(r) for r in top],
    }


def _pct(n: float, total: float) -> str:
    return f"{n / total:.0%}" if total else "—"


def en_markdown(stats: dict, regles: Regles, dernier_passage: dict | None = None) -> str:
    descriptions = {r.id: r.description for r in regles.liste}
    total, rejetes = stats["entres"], stats["rejetes"]
    lignes = [
        f"# Rapport de qualité — {stats['jour']}",
        "",
        f"Généré le {datetime.now(PARIS):%Y-%m-%d à %H:%M} (heure de Paris), cumul de la journée.",
        "",
        "## En bref",
        "",
        "| Entrés | Gardés | Rejetés | Taux de rejet |",
        "|---:|---:|---:|---:|",
        f"| {total} | {stats['gardes']} | {rejetes} | {_pct(rejetes, total)} |",
        "",
    ]
    if dernier_passage is not None:
        lignes += [
            f"Dernier passage : {dernier_passage['entres']} entrés, {dernier_passage['gardes']} "
            f"gardés, {dernier_passage['rejetes']} rejetés, "
            f"{dernier_passage.get('illisibles', 0)} fichiers illisibles.",
            "",
        ]
    lignes += [
        "## Les cinq rejets les plus fréquents",
        "",
        "| # | Règle | Source | Rejets |",
        "|---:|---|---|---:|",
        *(
            f"| {i} | `{t['regle']}` | {t['source']} | {t['n']} |"
            for i, t in enumerate(stats["top_rejets"], 1)
        ),
        "",
        "## Rejets par règle",
        "",
        "Part des rejets : une règle qui pèse très lourd mérite qu'on relise ses exemples.",
        "",
        "| Règle | Ce qu'elle écarte | Rejets | Part des rejets | Part des entrés | Exemple |",
        "|---|---|---:|---:|---:|---|",
        *(
            f"| `{r['regle']}` | {descriptions.get(r['regle'], '?')} | {r['n']} | "
            f"{_pct(r['n'], rejetes)} | {_pct(r['n'], total)} | {_cellule(r['exemple'])} |"
            for r in stats["par_regle"]
        ),
        "",
        "## Par source",
        "",
        f"⚠️ signale un taux de rejet au-dessus de {SEUIL_REJET_SOURCE:.0%}.",
        "",
        "| Source | Entrés | Gardés | Rejetés | Taux de rejet |",
        "|---|---:|---:|---:|---:|",
        *(
            f"| {s['source']} | {s['entres']} | {s['gardes']} | {s['rejetes']} | "
            f"{_pct(s['rejetes'], s['entres'])}"
            f"{' ⚠️' if s['taux_rejet'] > SEUIL_REJET_SOURCE else ''} |"
            for s in stats["par_source"]
        ),
        "",
    ]
    return "\n".join(lignes)


def _cellule(texte: str | None, limite: int = 120) -> str:
    texte = (texte or "").replace("|", "/").replace("\n", " ")
    return texte if len(texte) <= limite else texte[: limite - 1] + "…"


def ecrire_rapport(
    conn: psycopg.Connection,
    dossier: Path,
    jour: date | None = None,
    regles: Regles | None = None,
    dernier_passage: dict | None = None,
) -> tuple[Path, dict]:
    """Écrit (ou réécrit) le rapport du jour et renvoie son chemin et ses chiffres."""
    jour = jour or datetime.now(PARIS).date()
    stats = statistiques(conn, jour)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"qualite-{jour.isoformat()}.md"
    chemin.write_text(en_markdown(stats, regles or Regles(), dernier_passage), encoding="utf-8")
    return chemin, stats
