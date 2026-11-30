# La gazette

Revue de presse automatique : chaque matin à 7 h, les thèmes qui occupent la presse régionale et nationale, avec les liens vers les articles. Voir [docs/cadrage.md](docs/cadrage.md).

![CI](https://github.com/Aldric07/Projet_m2ops/actions/workflows/ci.yml/badge.svg)

## Lancer (deux commandes)

Prérequis : **Docker** (avec Compose) et **Git**.

```bash
git clone https://github.com/Aldric07/Projet_m2ops.git la-gazette && cd la-gazette
bin/dev
```

`bin/dev` démarre Postgres, prépare la base (migrations + sources, voir plus bas), construit l'image puis collecte une source (La Croix par défaut). Il affiche le nombre d'items reçus, écrits et ignorés (déjà présents), et les écrit dans `articles_bruts/<source>/`. Pour une autre source de [sources.csv](sources.csv) :

```bash
bin/dev --source "Sud Ouest"
```

Pour arrêter l'environnement : `docker compose down` (ajoute `-v` pour effacer aussi les données).

## Base de données

PostgreSQL, base `gazette`. Le schéma est décrit par des **migrations versionnées** dans [src/gazette/migrations/](src/gazette/migrations), et la table `sources` est remplie depuis [sources.csv](sources.csv).

`bin/dev` prépare la base tout seul (service Compose `migrate`). À la main :

```bash
docker compose run --rm migrate
```

Cette commande lance `gazette init` : elle applique les migrations en attente, puis synchronise `sources.csv`. Elle peut être relancée sans risque : une base à jour n'est pas modifiée. **Après une modification de `sources.csv`, relance-la.**

Voir l'état des sources :

```bash
docker compose exec postgres psql -U gazette -d gazette -c "SELECT nom, actif, echecs_consecutifs, derniere_reussite FROM sources ORDER BY nom;"
```

La commande `gazette` (installée avec le paquet) :

| Commande | Effet |
|---|---|
| `gazette migrate` | Applique les migrations en attente |
| `gazette sources sync` | Reporte `sources.csv` dans la table `sources` |
| `gazette init` | Les deux à la suite |

L'adresse de la base vient de la variable `DATABASE_URL`. Le détail des tables est dans [docs/donnees.md](docs/donnees.md).

## Tester

```bash
bin/test
```

Lance le lint (`ruff`) et les tests (`pytest`) dans un conteneur : seul Docker est nécessaire. Sans Docker : `python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest`.

**Tests de base de données.** Ils tournent sur un vrai PostgreSQL, dans une base `gazette_test` qu'ils recréent eux-mêmes, jamais dans la base de dev. Sans la variable `TEST_DATABASE_URL`, ils sont **sautés** (c'est le cas de `bin/test` pour l'instant). La CI, elle, les lance toujours. Pour les lancer en local avec un Postgres jetable :

```bash
docker run -d --name pg-essai -e POSTGRES_PASSWORD=essai -p 127.0.0.1:55432:5432 postgres:16-alpine
until docker exec pg-essai pg_isready -U postgres -q; do sleep 1; done
TEST_DATABASE_URL=postgresql://postgres:essai@127.0.0.1:55432/postgres .venv/bin/pytest -q
docker rm -f pg-essai
```

## Arborescence

| Chemin | Contenu |
|---|---|
| `src/gazette/` | Code : `flux.py` lit un flux RSS/Atom, `stockage.py` écrit les items dans `articles_bruts/` sans doublon, `collect.py` collecte une source ; `db.py` et `cli.py` gèrent la base et la commande `gazette` |
| `articles_bruts/` | Items bruts collectés, un JSON par article (jamais commités, voir [docs/donnees.md](docs/donnees.md)) |
| `src/gazette/migrations/` | Migrations SQL versionnées (`001_…`, `002_…`), appliquées dans l'ordre |
| `tests/` | Tests ; `tests/fixtures/` contient des flux enregistrés |
| `docs/` | Note de cadrage, stratégie CI/CD, pièges des flux, dictionnaire de données |
| `bin/` | `dev` et `test` |
| `sources.csv` | Les sources, leur flux, leurs conditions et si elles sont collectées |

## Contribuer

Lire [CONTRIBUTING.md](CONTRIBUTING.md) : une branche par sujet, une pull request relue, et la CI doit être verte avant le merge.
