"""Relecture humaine d'un échantillon (TD 6) : dix articles, sont-ils bien placés ?

`gazette relire` tire au hasard des articles rattachés à un thème du run, montre le thème et
quelques autres titres du même thème, et demande « bien placé ? ». Chaque réponse est gardée
dans `relectures` (qui, quand, commentaire) ; la part d'articles bien placés est ajoutée aux
métriques du run (`relecture_bien_places`), et dans MLflow quand il est joignable.
"""

from __future__ import annotations

import json
import random

import psycopg


def run_par_defaut(conn: psycopg.Connection) -> str | None:
    """Le run des thèmes du jour."""
    ligne = conn.execute("SELECT run_id FROM themes_du_jour LIMIT 1").fetchone()
    return ligne["run_id"] if ligne else None


def echantillon(
    conn: psycopg.Connection, run_id: str, taille: int, graine: int | None = None
) -> list[dict]:
    """`taille` articles du run rattachés à un thème, tirés au hasard, avec leur contexte."""
    lignes = conn.execute(
        """
        SELECT at.article_id, at.theme_id, at.probabilite, a.titre, a.source,
               t.nom AS theme, t.taille
        FROM articles_themes at
        JOIN articles_propres a ON a.id = at.article_id
        JOIN themes t ON t.id = at.theme_id
        WHERE at.run_id = %s
        ORDER BY at.article_id
        """,
        (run_id,),
    ).fetchall()
    tires = random.Random(graine).sample(lignes, min(taille, len(lignes)))
    for article in tires:
        article["voisins"] = [
            r["titre"]
            for r in conn.execute(
                """
                SELECT a.titre
                FROM articles_themes at JOIN articles_propres a ON a.id = at.article_id
                WHERE at.theme_id = %s AND at.article_id <> %s
                ORDER BY at.probabilite DESC LIMIT 3
                """,
                (article["theme_id"], article["article_id"]),
            )
        ]
    return tires


def enregistrer(conn: psycopg.Connection, run_id: str, reponses: list[dict], par_qui: str) -> dict:
    """Garde les réponses ({article_id, theme_id, bien_place, commentaire}) et met à jour les
    métriques du run. Renvoie le bilan de toutes les relectures de ce run."""
    with conn.transaction():
        for r in reponses:
            conn.execute(
                """
                INSERT INTO relectures (run_id, article_id, theme_id, bien_place, commentaire,
                    par_qui)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (run_id, article_id) DO UPDATE SET bien_place = EXCLUDED.bien_place,
                    commentaire = EXCLUDED.commentaire, par_qui = EXCLUDED.par_qui, le = now()
                """,
                (run_id, r["article_id"], r["theme_id"], r["bien_place"],
                 r.get("commentaire") or None, par_qui),
            )  # fmt: skip
        bilan = conn.execute(
            """
            SELECT count(*) AS relus, count(*) FILTER (WHERE bien_place) AS bien_places
            FROM relectures WHERE run_id = %s
            """,
            (run_id,),
        ).fetchone()
        part = round(bilan["bien_places"] / bilan["relus"], 3) if bilan["relus"] else None
        conn.execute(
            "UPDATE runs SET metriques = metriques || %s::jsonb WHERE run_id = %s",
            (json.dumps({"relecture_nb": bilan["relus"], "relecture_bien_places": part}), run_id),
        )
    return {"run_id": run_id, **bilan, "part_bien_places": part}
