# La gazette

Revue de presse automatique : chaque matin à 7 h, les thèmes qui occupent la presse régionale et nationale, avec les liens vers les articles. Voir [docs/cadrage.md](docs/cadrage.md).

![CI](https://github.com/Aldric07/Projet_m2ops/actions/workflows/ci.yml/badge.svg)

## Lancer (deux commandes)

Prérequis : **Docker** (avec Compose) et **Git**.

```bash
git clone https://github.com/Aldric07/Projet_m2ops.git la-gazette && cd la-gazette
bin/dev
```

`bin/dev` démarre Postgres, prépare la base (migrations + sources, voir plus bas), construit l'image puis **collecte toutes les sources actives**. Il affiche une ligne de journal JSON par source (items reçus, écrits, ignorés car déjà présents, durée) et écrit les items dans `articles_bruts/<source>/`. Pour une seule source de [sources.csv](sources.csv) :

```bash
bin/dev --source "Sud Ouest"
```

Pour arrêter l'environnement : `docker compose down` (ajoute `-v` pour effacer aussi les données).

## Collecte

`gazette collecter` fait le tour des sources actives, **l'une après l'autre** :

- requête polie : `User-Agent` qui nous identifie, `ETag` / `Last-Modified` (une réponse 304 veut dire « rien de nouveau »), timeout de 20 s ;
- une erreur passagère (503, 429, timeout…) est **réessayée** : 3 tentatives, attente de 2 s puis 4 s, ou le `Retry-After` du serveur ;
- au **3e échec consécutif**, la source est **mise en sommeil** et n'est plus contactée. Le passage finit alors avec le **code de sortie 1** et un journal en ERROR, pour que quelqu'un le voie ;
- si c'est **la machine** qui n'a plus de réseau (aucun nom de domaine ne se résout : Mac en veille, Wi-Fi coupé), le passage s'arrête **sans compter d'échec** aux sources, et finit avec le code de sortie 1 ;
- une source en erreur n'arrête jamais les autres ; chaque passage laisse une ligne dans la table `collectes`.

Voir l'état des sources (actif, sommeil, échecs, articles écrits, dernière réussite, dernière erreur) :

```bash
docker compose run --rm --no-deps app sources etat
```

Réveiller une source mise en sommeil, une fois le problème compris ou corrigé :

```bash
docker compose run --rm --no-deps app sources reactiver "Sud Ouest"
```

## Orchestration : la collecte toute seule, toutes les 30 min

```bash
bin/orchestrer
```

Démarre **Airflow** dans un conteneur dédié : le DAG `collecte_flux` lance `gazette init` puis `gazette collecter` **toutes les 30 minutes**, sans que personne n'appuie. Interface : **http://localhost:8081** (seulement depuis la machine). Un passage passe au **rouge** quand une source est mise en sommeil. Lancer un passage tout de suite : `docker compose exec airflow airflow dags trigger collecte_flux`. Choix, réglages et procédures : [docs/orchestration.md](docs/orchestration.md).

## Nettoyage et qualité (TD 4)

À chaque passage, après la collecte :

- **`gazette nettoyer`** normalise les nouveaux items bruts, applique les **14 règles d'exclusion** de [src/gazette/regles.toml](src/gazette/regles.toml) (publi-reportages, programmes télé, jeux, titres cassés, articles de plus de 24 h, doublons exacts et approximatifs…), range chaque item dans **`articles_propres`** ou **`rejets`** (avec la règle), publie les métriques et réécrit le **rapport du jour** `rapports/qualite-YYYY-MM-DD.md` ;
- **`gazette controler`** vérifie des faits sur les données réelles (aucune date future, aucun titre vide, aucune source rejetée à plus de 80 %, collecte récente…) et **alerte par mail** quand l'un devient faux.

Règles, contrôles et ajustements : [docs/qualite.md](docs/qualite.md). Pour l'alerte, copier `.env.example` en `.env` et le remplir (destinataires, compte d'envoi) ; `.env` n'est jamais commité.

## Thèmes du jour (TD 5)

Chaque matin à 6 h 40, le DAG Airflow **`themes_du_jour`** regroupe les articles propres des dernières 24 h : embeddings multilingues (modèle et révision épinglés), **HDBSCAN**, nommage par mots-clés (c-TF-IDF). Les thèmes vont dans les tables `themes` et `articles_themes`, et **chaque run est tracé** dans la table `runs` et dans **MLflow** : **http://localhost:5001**. Paramètres : [config/clustering.yaml](config/clustering.yaml). Modèle, runs et où regarder : [docs/mlops.md](docs/mlops.md). Depuis le TD 6, chaque run est **évalué** ([config/evaluation.yaml](config/evaluation.yaml)), la version en service vient du **registre** `versions_modele`, et un changement de paramètres passe par la CI ; fiche modèle : [docs/fiche-modele.md](docs/fiche-modele.md).

```bash
docker compose exec airflow airflow dags trigger themes_du_jour     # un run tout de suite
docker compose exec postgres psql -U gazette -d gazette -c "SELECT numero, nom, taille FROM themes_du_jour ORDER BY numero;"
```

## Base de données

PostgreSQL, base `gazette`. Le schéma est décrit par des **migrations versionnées** dans [src/gazette/migrations/](src/gazette/migrations), et la table `sources` est remplie depuis [sources.csv](sources.csv).

`bin/dev` prépare la base tout seul (service Compose `migrate`). À la main :

```bash
docker compose run --rm migrate
```

Cette commande lance `gazette init` : elle applique les migrations en attente, puis synchronise `sources.csv`. Elle peut être relancée sans risque : une base à jour n'est pas modifiée. **Après une modification de `sources.csv`, relance-la.**

La commande `gazette` (installée avec le paquet, et point d'entrée de l'image Docker) :

| Commande | Effet |
|---|---|
| `gazette migrate` | Applique les migrations en attente |
| `gazette sources sync` | Reporte `sources.csv` dans la table `sources` |
| `gazette init` | Les deux à la suite |
| `gazette collecter [--source NOM]` | Collecte les sources actives (ou seulement `NOM`, option répétable) ; code de sortie 1 si une source vient d'être mise en sommeil |
| `gazette sources etat` | Tableau de l'état de chaque source |
| `gazette sources reactiver NOM` | Réveille une source mise en sommeil |
| `gazette nettoyer` | Items bruts → `articles_propres` / `rejets`, métriques, rapport du jour |
| `gazette controler` | Contrôles de qualité, métriques, alerte ; code de sortie 1 si un fait est faux |
| `gazette regrouper` | Thèmes des dernières 24 h, run tracé (table `runs` et MLflow) |
| `gazette evaluer` | Verdict du dernier run (seuils, dérive) : thèmes publiés ou retirés, version candidate promue ou recalée |
| `gazette modele etat` / `en-service` | Registre des versions, version qui tourne |
| `gazette modele retour-arriere --par QUI` | Remet en service la version précédente (tracé) |
| `gazette relire --par QUI` | Relecture humaine de 10 articles du jour, gardée en base |
| `gazette reference exporter` | Fige les données du dernier run pour l'évaluation en CI |

L'adresse de la base vient de la variable `DATABASE_URL`, le dossier des items de `ARTICLES_BRUTS`. Le détail des tables et des items est dans [docs/donnees.md](docs/donnees.md).

## Tester

```bash
bin/test
```

Lance le lint (`ruff`) et les tests (`pytest`) dans un conteneur : seul Docker est nécessaire. Sans Docker : `python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest`.

**Tests de base de données.** Ils tournent sur un vrai PostgreSQL, dans une base `gazette_test` qu'ils recréent eux-mêmes, jamais dans la base de dev. Sans la variable `TEST_DATABASE_URL`, ils sont **sautés** (c'est le cas de `bin/test` pour l'instant). La CI, elle, les lance toujours. Pour les lancer en local avec un Postgres jetable, démarré puis supprimé par la même commande :

```bash
docker rm -f pg-essai 2>/dev/null; docker run -d --name pg-essai -e POSTGRES_PASSWORD=essai -p 127.0.0.1:55432:5432 postgres:16-alpine >/dev/null && sleep 6 && TEST_DATABASE_URL=postgresql://postgres:essai@127.0.0.1:55432/postgres .venv/bin/pytest -q; docker rm -f pg-essai >/dev/null
```

Les tests du collecteur utilisent un **faux serveur de flux local** (aucun appel aux vrais éditeurs) et n'attendent jamais vraiment entre deux tentatives. Parmi eux, les deux tests demandés par le TD 3 : `test_source_en_panne_503_reessayee_puis_mise_en_sommeil` et `test_deux_passages_zero_doublon`.

## Arborescence

| Chemin | Contenu |
|---|---|
| `src/gazette/` | Code : `collecteur.py` fait le tour des sources ; `http.py` télécharge poliment et réessaie ; `flux.py` lit un flux RSS/Atom ; `stockage.py` écrit les items dans `articles_bruts/` sans doublon ; `journal.py` écrit les journaux JSON ; `db.py` et `cli.py` gèrent la base et la commande `gazette` |
| `articles_bruts/` | Items bruts collectés, un JSON par article (jamais commités, voir [docs/donnees.md](docs/donnees.md)) |
| `src/gazette/migrations/` | Migrations SQL versionnées (`001_…`, `002_…`), appliquées dans l'ordre |
| `tests/` | Tests ; `tests/fixtures/` contient des flux enregistrés |
| `docs/` | Note de cadrage, stratégie CI/CD, pièges des flux, dictionnaire de données, orchestration |
| `bin/` | `dev` (une collecte à la main), `orchestrer` (Airflow), `test` |
| `dags/` | Les DAG Airflow : `collecte_flux` (toutes les 30 min) et `themes_du_jour` (6 h 40) |
| `config/` | `clustering.yaml` : les paramètres du regroupement par thèmes |
| `scripts/` | `comparer_regroupements.py` : k-means, HDBSCAN et hiérarchique sur un jeu d'articles |
| `infra/airflow/` | L'image Airflow, avec notre paquet installé dedans |
| `sources.csv` | Les sources, leur flux, leurs conditions et si elles sont collectées |

## Contribuer

Lire [CONTRIBUTING.md](CONTRIBUTING.md) : une branche par sujet, une pull request relue, et la CI doit être verte avant le merge.
