# syntax=docker/dockerfile:1
# Image Airflow de La gazette : Airflow 3.3.1 + notre paquet `gazette`, pour que le DAG
# puisse appeler directement `gazette init`, `collecter`, `nettoyer`, `controler`, `regrouper`.
#
# Airflow 3.3.1 (août 2026), version stable ; l'image officielle contient déjà le pilote
# PostgreSQL (psycopg 3) et SQLAlchemy 2, utilisés pour la base de métadonnées `airflow`.
ARG AIRFLOW_VERSION=3.3.1
FROM apache/airflow:${AIRFLOW_VERSION}

ARG AIRFLOW_VERSION=3.3.1
ARG PYTHON_VERSION=3.13

# PyTorch en version CPU seulement (TD 5, embeddings) : sans les bibliothèques CUDA, l'image
# reste raisonnable. Installé avant notre paquet, depuis l'index CPU officiel de PyTorch.
RUN pip install --no-cache-dir "torch==2.15.0" --index-url https://download.pytorch.org/whl/cpu

# Notre paquet (avec le regroupement et les embeddings), installé avec le fichier de
# contraintes officiel d'Airflow : aucune dépendance d'Airflow ne peut être mise à jour par erreur.
COPY --chown=airflow:root pyproject.toml /opt/gazette/pyproject.toml
COPY --chown=airflow:root src /opt/gazette/src
RUN pip install --no-cache-dir \
      "apache-airflow==${AIRFLOW_VERSION}" \
      "/opt/gazette[themes,embeddings]" \
      -c "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt"

# Dossier du cache des modèles (volume `modeles`), créé ici au nom de l'utilisateur `airflow` :
# un volume neuf reprend le propriétaire du dossier de l'image. Sans ça, le volume appartient
# à root et le téléchargement du modèle échoue (PermissionError, constaté le 30/11).
RUN mkdir -p /opt/airflow/modeles

# On reste sur l'utilisateur non root `airflow` de l'image officielle.
