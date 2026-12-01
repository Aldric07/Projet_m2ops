"""DAG « themes_du_jour » : les thèmes des dernières 24 h, chaque matin (TD 5).

Deux tâches, à la suite :
1. nettoyer : `gazette nettoyer` — les derniers items bruts passent dans articles_propres, pour
   que le regroupement voie tout ce qui a été collecté ;
2. regrouper : `gazette regrouper` — embeddings (cache), HDBSCAN, nommage c-TF-IDF, thèmes en
   base ; le run est tracé dans la table `runs` et dans MLflow (http://localhost:5001).

À 6 h 40 (heure de Paris), en avance sur l'édition de 7 h, et décalé de la collecte de 6 h 30
pour ne pas nettoyer en même temps qu'elle. Paramètres : config/clustering.yaml.
Détails : docs/mlops.md.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pendulum
from airflow.sdk import dag, task

PARIS = pendulum.timezone("Europe/Paris")


def _gazette(*arguments: str) -> None:
    """Lance la commande `gazette` dans le processus de la tâche ; échoue si elle échoue."""
    from gazette.cli import main  # import ici : le DAG reste rapide à analyser

    code = main(list(arguments))
    if code != 0:
        raise RuntimeError(f"`gazette {' '.join(arguments)}` a terminé avec le code {code}")


@dag(
    dag_id="themes_du_jour",
    description="Regroupement par thèmes des articles propres des dernières 24 h, run tracé",
    schedule="40 6 * * *",
    start_date=datetime(2026, 11, 1, tzinfo=PARIS),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(minutes=30),
    default_args={
        # Une relance : le premier lancement télécharge le modèle (~470 Mo), une coupure réseau
        # passagère ne doit pas priver la journée de ses thèmes.
        "retries": 1,
        "retry_delay": timedelta(minutes=5),
        "execution_timeout": timedelta(minutes=20),
    },
    tags=["gazette", "themes", "mlops"],
)
def themes_du_jour():
    @task
    def nettoyer() -> None:
        _gazette("nettoyer")

    @task
    def regrouper() -> None:
        _gazette("regrouper")

    nettoyer() >> regrouper()


themes_du_jour()
