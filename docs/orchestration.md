# Orchestration : la collecte tourne seule

La collecte est lancée **toutes les 30 minutes par Airflow**, sans que personne n'appuie.
Tout est décrit en code : l'image (`infra/airflow/Dockerfile`), le service (`docker-compose.yml`)
et la planification (`dags/collecte_flux.py`). Rien ne s'installe sur la machine à part Docker.

## Le choix d'Airflow

| | Airflow (retenu) | cron | Boucle `while True` + `sleep` |
|---|---|---|---|
| Planification | ✅ expression cron dans le DAG | ✅ | ⚠️ à coder soi-même |
| Décrit en code, versionné | ✅ le DAG est dans le dépôt | ⚠️ crontab de la machine | ✅ |
| Historique des passages | ✅ chaque passage, son état, sa durée | ❌ | ❌ |
| Journaux consultables | ✅ par passage et par tâche, dans l'interface | ⚠️ fichiers à configurer | ⚠️ |
| Un échec se voit | ✅ passage en rouge | ❌ silencieux | ❌ silencieux |
| Relancer un passage | ✅ un clic ou une commande | ⚠️ à la main | ⚠️ à la main |
| Repart après un redémarrage | ✅ `restart: unless-stopped` | ✅ | ❌ si le processus meurt |
| Enchaîner des étapes (TD suivants) | ✅ dépendances entre tâches | ❌ | ❌ |
| Coût | ⚠️ ~1 Go d'image, ~1,5 Go de mémoire | ✅ nul | ✅ nul |

Airflow était déjà le choix de la note de cadrage ; il servira aussi à enchaîner nettoyage et
regroupement par thèmes aux TD suivants.

**Un seul conteneur (`airflow standalone`).** L'installation officielle sépare les composants
(serveur web, planificateur, analyse des DAG, workers, Redis) en 5 à 7 conteneurs. Pour une
collecte toutes les 30 minutes sur la machine d'un membre, `standalone` lance tous les composants
dans un seul conteneur, avec l'exécuteur local. C'est le mode prévu pour le développement : à la
mise en production, on séparera les composants. Les métadonnées d'Airflow sont rangées dans une
base `airflow`, séparée de notre base `gazette`, sur le même PostgreSQL.

**Version.** Airflow 3.3.1 (août 2026), image officielle, Python 3.13. Notre paquet est installé
dans l'image avec le fichier de contraintes officiel d'Airflow, pour ne casser aucune de ses
dépendances.

## Le DAG `collecte_flux`

| Réglage | Valeur | Pourquoi |
|---|---|---|
| `schedule` | `*/30 * * * *` | Toutes les 30 min. Le `Cache-Control` le plus long relevé est de 10 min et L'Humanité annonce une mise à jour horaire (`docs/flux.md`) : plus souvent ne servirait à rien, moins souvent ferait rater des articles sur les flux courts. |
| `catchup` | `False` | Au démarrage, on ne rattrape pas les passages manqués pendant l'arrêt. |
| `max_active_runs` | `1` | Jamais deux collectes en même temps : politesse envers les éditeurs. |
| `dagrun_timeout` | 20 min | Un passage bloqué n'empêche pas le suivant. |
| `retries` | `0` | Le collecteur réessaie déjà chaque source (3 tentatives) et le passage suivant arrive 30 min après. Surtout, une relance automatique **effacerait le rouge** d'une mise en sommeil : au 2e essai, la source endormie n'est plus contactée, donc tout serait vert. |

**Quatre tâches, à la suite** (les deux dernières ajoutées au TD 4) :

1. **`preparer_base`** : `gazette init`, migrations et synchronisation de `sources.csv`. C'est
   idempotent, et `sources.csv` fait foi : une source ajoutée, ou une URL corrigée, est prise en
   compte au passage suivant. Une resynchronisation ne réveille jamais une source en sommeil.
2. **`collecter`** : `gazette collecter`, les sources actives une à une. Si une source vient d'être
   mise en sommeil, la commande sort avec le code 1 : **la tâche passe au rouge**. Même chose si
   la machine n'a pas de réseau, mais alors aucune source n'est pénalisée ni endormie.
3. **`nettoyer`** : `gazette nettoyer`, règles d'exclusion, `articles_propres` / `rejets`,
   métriques et rapport du jour (`rapports/`).
4. **`controler`** : `gazette controler`, faits vérifiés sur les données, alerte par mail quand
   l'un devient faux ; la tâche reste rouge tant qu'un fait est faux.

`nettoyer` et `controler` tournent **même si la collecte a échoué** (`trigger_rule="all_done"`) :
les items déjà collectés sont traités, et les contrôles disent ce qui ne va pas.

**Le DAG est lu dans le dossier du projet** (`AIRFLOW__CORE__DAGS_FOLDER=/opt/gazette/projet/dags`),
et non dans un montage du seul dossier `dags/` : celui-ci se décrochait dès que Git supprimait et
recréait `dags/` en changeant de branche (le DAG disparaissait d'Airflow, plus aucun passage).

Un échec isolé (une source qui échoue 1 ou 2 fois) laisse le passage **vert** : il est visible dans
les journaux et dans `gazette sources etat`, mais ce n'est pas encore une alerte. Seule la mise en
sommeil fait passer au rouge.

## Lancer, surveiller, intervenir

```bash
bin/orchestrer
```

Construit les images, prépare les bases, démarre Airflow en fond et attend qu'il réponde.
L'interface est sur **http://localhost:8081**, accessible seulement depuis la machine, sans mot de
passe. Le port 8081 évite le 8080, souvent pris ; il se change avec `AIRFLOW_PORT=8090` dans un
fichier `.env`.

| Je veux… | Commande |
|---|---|
| Lancer un passage tout de suite | `docker compose exec airflow airflow dags trigger collecte_flux` (ou le bouton ▶ de l'interface) |
| Voir les derniers passages | `docker compose exec airflow airflow dags list-runs collecte_flux` |
| Vérifier que le DAG se charge | `docker compose exec airflow airflow dags list-import-errors` (doit répondre « No data found ») |
| Voir l'état des sources | `docker compose run --rm --no-deps app sources etat` |
| Réveiller une source endormie | `docker compose run --rm --no-deps app sources reactiver "Nom"` |
| Lire les journaux d'Airflow | `docker compose logs -f airflow` |
| Arrêter | `docker compose stop airflow` |

**Un passage est rouge ?** Dans l'interface, ouvrir le passage, puis la tâche `collecter`, puis ses
journaux : chaque source y a une ligne JSON. Les lignes `"niveau": "ERROR"` et
`"statut": "sommeil"` donnent la source et l'erreur. Corriger (URL dans `sources.csv`, ou attendre
le retour de l'éditeur), puis réveiller la source avec `sources reactiver`.

## Laisser tourner jusqu'à la prochaine séance

- La machine reste **branchée et sans mise en veille** : `caffeinate -s` dans un terminal sur macOS.
- **Docker Desktop démarre avec la session** : Réglages → General → *Start Docker Desktop when you
  sign in*.
- Avec `restart: unless-stopped`, Airflow repart tout seul après un redémarrage de Docker ;
  `catchup = False` évite qu'il rattrape d'un coup les passages manqués.
- À la reprise : `sources etat` donne, par source, les articles écrits, les échecs et le nombre de
  mises en sommeil.

## Vérifié le 30/11/2026

- DAG chargé sans erreur, actif dès le démarrage, planifié `*/30 * * * *` ; un passage planifié
  lancé tout seul au démarrage, puis des passages manuels : 11 sources collectées, journaux JSON
  visibles dans la tâche `collecter`, fichiers écrits dans `articles_bruts/`.
- URL de La Croix cassée dans `sources.csv` : passages vert, vert, puis **rouge** au 3e (mise en
  sommeil) ; après correction et `sources reactiver`, de nouveau vert.
- Un défaut trouvé pendant cet essai : `sources.csv` monté seul dans le conteneur perdait le lien
  dès que le fichier était modifié (`FileNotFoundError`). Corrigé en montant le dossier du projet.

## Le DAG `themes_du_jour` (TD 5)

Chaque jour à **6 h 40** : `nettoyer` puis `regrouper` (thèmes des dernières 24 h, run tracé dans
la table `runs` et dans MLflow). Décalé de la collecte de 6 h 30 pour ne pas nettoyer en même
temps qu'elle ; une relance après 5 min (le premier lancement télécharge le modèle). Détails :
[mlops.md](mlops.md).
