"""DAG « collecte_flux » : la collecte de La gazette, toutes les 30 minutes, toute seule.

Quatre tâches, à la suite :
1. preparer_base : `gazette init` — migrations et synchronisation de sources.csv (idempotent :
   une source ajoutée au CSV est prise en compte au passage suivant) ;
2. collecter : `gazette collecter` — les sources actives, une à une, avec reprise sur erreur
   passagère. Si une source vient d'être mise en sommeil, la commande sort avec le code 1 :
   la tâche échoue et passe au rouge dans Airflow, pour que quelqu'un le voie ;
3. nettoyer : `gazette nettoyer` — normalisation, règles d'exclusion, articles_propres /
   rejets, métriques et rapport de qualité du jour (rapports/qualite-YYYY-MM-DD.md) ;
4. controler : `gazette controler` — faits vérifiés sur les données ; si l'un devient faux,
   alerte par mail (et webhook) ; la tâche reste rouge tant qu'un fait est faux.
nettoyer et controler tournent même si la collecte a échoué (trigger_rule « all_done ») :
les items déjà collectés sont traités, et les contrôles disent ce qui ne va pas.

Configuration par variables d'environnement (cf. docker-compose.yml) : DATABASE_URL,
ARTICLES_BRUTS, GAZETTE_SOURCES_CSV, RAPPORTS, ALERTE_*.
Détails et justification : docs/orchestration.md.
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
        raise RuntimeError(
            f"`gazette {' '.join(arguments)}` a terminé avec le code {code} : voir les journaux"
            " ci-dessus (source mise en sommeil ? `gazette sources etat` pour le détail)"
        )


@dag(
    dag_id="collecte_flux",
    description="Collecte des flux RSS de sources.csv vers articles_bruts/, toutes les 30 min",
    schedule="*/30 * * * *",
    start_date=datetime(2026, 11, 1, tzinfo=PARIS),
    catchup=False,  # au démarrage, on ne rattrape pas les passages manqués
    max_active_runs=1,  # jamais deux collectes en même temps : politesse envers les éditeurs
    dagrun_timeout=timedelta(minutes=20),  # un passage bloqué n'empêche pas le suivant
    default_args={
        # Pas de relance automatique : le collecteur réessaie déjà chaque source, le passage
        # suivant arrive 30 min après, et une relance effacerait le rouge d'une mise en sommeil
        # (au 2e essai, la source endormie n'est plus contactée, donc tout serait vert).
        "retries": 0,
        "execution_timeout": timedelta(minutes=15),
    },
    tags=["gazette", "collecte"],
)
def collecte_flux():
    @task
    def preparer_base() -> None:
        _gazette("init")

    @task
    def collecter() -> None:
        _gazette("collecter")

    @task(trigger_rule="all_done")
    def nettoyer() -> None:
        _gazette("nettoyer")

    @task(trigger_rule="all_done")
    def controler() -> None:
        _gazette("controler")

    preparer_base() >> collecter() >> nettoyer() >> controler()


collecte_flux()
