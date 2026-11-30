# syntax=docker/dockerfile:1
# Image Airflow de La gazette : Airflow 3.3.1 + notre paquet `gazette`, pour que le DAG
# puisse appeler directement `gazette init` et `gazette collecter`.
#
# Airflow 3.3.1 (août 2026), version stable ; l'image officielle contient déjà le pilote
# PostgreSQL (psycopg 3) et SQLAlchemy 2, utilisés pour la base de métadonnées `airflow`.
ARG AIRFLOW_VERSION=3.3.1
FROM apache/airflow:${AIRFLOW_VERSION}

ARG AIRFLOW_VERSION=3.3.1
ARG PYTHON_VERSION=3.13

# Notre paquet, installé avec le fichier de contraintes officiel d'Airflow :
# aucune dépendance d'Airflow ne peut être mise à jour par erreur.
COPY --chown=airflow:root pyproject.toml /opt/gazette/pyproject.toml
COPY --chown=airflow:root src /opt/gazette/src
RUN pip install --no-cache-dir \
      "apache-airflow==${AIRFLOW_VERSION}" \
      /opt/gazette \
      -c "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt"

# On reste sur l'utilisateur non root `airflow` de l'image officielle.
