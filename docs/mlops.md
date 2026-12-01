# MLOps : regroupement par thèmes (TD 5 et TD 6)

> **TD 6** : chaque run est **évalué** (seuils, dérive), un **registre** dit quelle version
> tourne, un changement de paramètres est **promu par la CI**, et un **retour arrière** se fait
> en une commande. Voir [plus bas](#td-6--évaluer-versionner-déployer) et la
> [fiche modèle](fiche-modele.md).

Chaque matin, le pipeline prend les articles propres des **dernières 24 h**, les transforme en
vecteurs, les **regroupe** en thèmes, **nomme** chaque thème et range le tout en base. Chaque
exécution (un *run*) est **tracée** : données d'entrée, paramètres, métriques, artefacts. On sait
toujours quel run a produit les thèmes en base.

## La chaîne

| Étape | Quoi | Où |
|---|---|---|
| Données | Articles propres publiés dans les 24 h précédant le run, triés par `id` | `gazette/embeddings.py` |
| Embeddings | Titre + extrait → vecteur de 384 dimensions, normalisé ; **cache** en base | table `embeddings` |
| Regroupement | **HDBSCAN** : trouve seul le nombre de thèmes, laisse les articles isolés dans le bruit | `gazette/regroupement.py` |
| Nommage | **c-TF-IDF** : les mots fréquents dans le thème et rares ailleurs ; nom = 3 premiers mots-clés | idem |
| Stockage | `themes (run_id, nom, mots_cles, taille)` et `articles_themes (run_id, article_id, theme_id, probabilite)` | migration `006` |
| Traçage | Table `runs` + serveur **MLflow** | `gazette/themes.py` |
| Déclenchement | DAG Airflow **`themes_du_jour`**, chaque jour à **6 h 40** : `nettoyer` puis `regrouper` | `dags/themes_du_jour.py` |

Lancer un run à la main (le pipeline le fait tout seul chaque matin) :

```bash
docker compose exec airflow airflow dags trigger themes_du_jour
```

## Le modèle et sa version

| | |
|---|---|
| Modèle | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (multilingue, 384 dimensions, licence Apache 2.0) |
| Révision | **`e8f8c211226b894fcb81acc59f3b34ba3efd5f42`**, épinglée dans `config/clustering.yaml` : le même texte donne toujours le même vecteur, même si l'auteur publie une nouvelle version |
| Exécution | CPU, environ 7 s pour 550 articles ; PyTorch CPU 2.15 dans l'image Airflow |
| Cache | Table `embeddings`, clé `(article_id, modele, revision)` : un article n'est vectorisé qu'une fois par version de modèle. Changer de modèle ou de révision recalcule tout, sans écraser les anciens vecteurs. |
| Fichiers du modèle | Téléchargés une fois (~470 Mo) dans le volume Docker `modeles` |

Pas de fine-tuning : le modèle est utilisé tel quel.

## Les paramètres

Tous dans [`config/clustering.yaml`](../config/clustering.yaml) (fenêtre, modèle et révision,
HDBSCAN, nommage). Depuis le TD 6, le pipeline ne lit plus ce fichier directement : il lit les
paramètres de la **version en service** du registre (`versions_modele`). Changer un paramètre,
c'est une PR qui modifie ce fichier ; le circuit de promotion est décrit
[plus bas](#le-circuit-de-promotion-par-la-ci).

Pourquoi HDBSCAN plutôt que k-means ou le regroupement hiérarchique : voir la comparaison sur les
vrais articles dans [`regroupements-comparaison.md`](regroupements-comparaison.md).

## Ce qu'un run trace

| Catégorie | Contenu | Table `runs` | MLflow |
|---|---|---|---|
| Données | Fenêtre (début, fin), nombre d'articles, **empreinte SHA-256** de l'entrée (id, titre, extrait) | `fenetre_debut`, `fenetre_fin`, `nb_articles`, `hash_entree` | paramètres `donnees.*` |
| Modèle | Nom et révision | `modele`, `revision` | paramètres `embeddings.*`, tags |
| Paramètres | Tout `config/clustering.yaml` | `parametres` (JSON) | paramètres `regroupement.*`, `nommage.*` |
| Métriques | Nombre de thèmes, taille médiane et maximale, **part de bruit**, **silhouette** (cosinus, hors bruit), embeddings calculés / en cache, durée | `metriques` (JSON) | métriques |
| Artefacts | `themes.json` (thèmes nommés, mots-clés, sources, exemples), `affectations.csv` (article → thème, probabilité), `config.json` | `artefacts` (liste + adresse MLflow) | artefacts |
| Statut | `en_cours`, `reussi` ou `echoue` (avec l'erreur) | `statut`, `erreur` | statut FINISHED / FAILED |

Deux runs sur exactement les mêmes articles ont la même empreinte d'entrée, et, avec les mêmes
paramètres, les mêmes thèmes (testé : `test_reproductible_meme_entree_memes_themes`).

## Où regarder

**Dans MLflow** : http://localhost:5001 (seulement depuis la machine), expérience
**`la-gazette-themes`**. Chaque run porte le tag `gazette.run_id`, le même identifiant que dans la
table `runs`. On y compare les métriques de plusieurs runs et on télécharge leurs artefacts.

**En SQL** : quel run a produit les thèmes en base, et lesquels :

```sql
-- Les runs, du plus récent au plus ancien
SELECT run_id, statut, nb_articles, metriques->>'nb_themes' AS themes,
       metriques->>'part_bruit' AS bruit, metriques->>'silhouette' AS silhouette, mlflow_run_id
FROM runs ORDER BY debut DESC;

-- Les thèmes du jour : ceux du dernier run réussi (vue themes_du_jour)
SELECT numero, nom, taille, mots_cles, run_id FROM themes_du_jour ORDER BY numero;

-- Les articles d'un thème
SELECT a.source, a.titre FROM articles_themes t JOIN articles_propres a ON a.id = t.article_id
WHERE t.theme_id = 42 ORDER BY t.probabilite DESC;
```

Depuis le terminal : `docker compose exec postgres psql -U gazette -d gazette -c "…"`.

**Dans Airflow** (http://localhost:8081) : le DAG `themes_du_jour`, ses passages, et les journaux
de la tâche `regrouper` (une ligne JSON `run_themes_termine` avec le `run_id` et les métriques).

## Ce qui a été constaté en le mettant en place

- Un run qui échoue est bien tracé : les premiers essais ont échoué sur une erreur de permission
  (le volume du cache des modèles appartenait à `root`). Ils sont dans `runs` avec `statut =
  echoue` et l'erreur, et dans MLflow en FAILED. Corrigé en créant le dossier dans l'image.
- Sur un petit jeu de test, HDBSCAN peut **rattacher faiblement** un article isolé à un thème
  (probabilité 0,41 contre 0,82 à 1 pour les vrais membres). La probabilité est gardée dans
  `articles_themes` : ignorer les rattachements sous 0,5 est une piste à évaluer au TD 6.

- **Run interrompu le 01/12** (`20261201T063235Z-51fbe3`) : le Mac était en veille à 6 h 40, le
  run est parti à 7 h 32 ; au réveil, le réseau n'était pas encore là et le chargement du modèle
  a insisté auprès de Hugging Face jusqu'à ce qu'Airflow arrête la tâche (délai dépassé). Le run
  est resté `en_cours` dans `runs` et RUNNING sans artefacts dans MLflow (« No Artifacts
  Recorded »). Trois corrections :
  1. le modèle se charge **d'abord sans réseau** depuis le cache (`local_files_only`), et ne
     télécharge que s'il n'est pas encore là ;
  2. l'identifiant MLflow est enregistré dans `runs` **dès le début** du run, pas à la fin ;
  3. chaque run commence par **clore les runs restés `en_cours` depuis plus d'une heure** :
     `echoue` avec l'erreur « interrompu… » dans `runs`, FAILED dans MLflow
     (`clore_runs_interrompus`, testé).
  Le run suivant (`20261201T110815Z-b2db3d`) a réussi. Pour que le run de 6 h 40 parte à l'heure,
  le Mac doit rester éveillé (`caffeinate -s`).

## Les thèmes du jour

Produits par le run **`20261201T110815Z-b2db3d`** (MLflow : `9b51f39408504fd3ab22a5f66936f126`), sur les articles propres publiés du 30/11 12:08
au 01/12 12:08 (heure de Paris) : **382 articles, 29 thèmes, 54 % de bruit, silhouette 0,340**.

Les 15 plus grands :

| # | Nom | Articles | Mots-clés |
|---:|---|---:|---|
| 1 | sarkozy · nicolas · financement | 31 | sarkozy, nicolas, financement, libyen, appel, condamne |
| 2 | fouilles · marion · wagon | 12 | fouilles, marion, wagon, disparition, cold, agen |
| 3 | sanchez · pedro · legislatives | 11 | sanchez, pedro, legislatives, defaite, socialiste, espagne |
| 4 | ukraine · guerre · russie | 9 | ukraine, guerre, russie, estonie, frontiere, moscou |
| 5 | greve · mobilisation · salaries | 8 | greve, mobilisation, salaries, 1er, journee, salaires |
| 6 | centre · gerard · larcher | 8 | centre, gerard, larcher, lisnard, david, philippe |
| 7 | noel · annee · fin | 7 | noel, annee, fin, rouge, avent, fetes |
| 8 | accord · melenchon · jean-luc | 7 | accord, melenchon, jean-luc, coalition, ecologistes, tondelier |
| 9 | bielle-biarrey · louis · ailier | 7 | bielle-biarrey, louis, ailier, perone, fracture, afrique |
| 10 | sofia · bulgare · violences | 6 | sofia, bulgare, violences, bulgares, meurtre, om-levski |
| 11 | tsunami · littoral · risque | 5 | tsunami, littoral, risque, azur, exercice, alerte |
| 12 | coupe · 32es · tirage | 5 | coupe, 32es, tirage, finale, adversaire, clubs |
| 13 | extreme · droite · espagne | 5 | extreme, droite, espagne, pouvoir, vox, parti |
| 14 | anthropic · innovation · developpement | 4 | anthropic, innovation, developpement, acceleration, industrie, modeles |
| 15 | prix · augmenter · automatique | 4 | prix, augmenter, automatique, chute, consommation, gaz |

À comparer avec la veille (run `20261130T225520Z-2b5fbf` : 547 articles, 43 thèmes, 50 % de bruit,
silhouette 0,354) : les grands sujets se retrouvent (Sarkozy, Marion Wagon, grève, Mélenchon,
Bielle-Biarrey), mais « droite · espagne » de la veille est **coupé en deux** aujourd'hui
(Sánchez d'un côté, l'extrême droite espagnole de l'autre) : une observation pour le TD 6.

**Historique des runs** (dans `runs` et dans MLflow) :

| Run | Statut | Ce qu'il montre |
|---|---|---|
| 4 runs du 30/11, 23 h 40 à 23 h 51 | échoué | Erreur de permission sur le cache du modèle : échecs bien tracés (FAILED, erreur gardée) |
| `20261130T225250Z-cfa869` | réussi | Premier run : 547 vecteurs calculés, 28 s. Mots-clés « lalaska », « dassises » : apostrophe typographique mal découpée |
| `20261130T225520Z-2b5fbf` | réussi | Après correction du découpage : **mêmes 43 thèmes, même silhouette** (reproductible, même empreinte `61f0409332cd`), 547 vecteurs lus dans le cache, 0,5 s ; mots-clés « alaska », « assises » |
| `20261201T063235Z-51fbe3` | échoué | Run du matin interrompu (veille, pas de réseau) ; clos après coup en « interrompu », FAILED dans MLflow |
| `20261201T110815Z-b2db3d` | réussi | Après correction : modèle chargé sans réseau, 382 articles, 29 thèmes |

## TD 6 : évaluer, versionner, déployer

```
nettoyer ─► regrouper ─► evaluer            (DAG themes_du_jour, chaque jour à 6 h 40)
              │             │
              │             ├─ accepté / revue : thèmes publiés (vue themes_du_jour)
              │             └─ recalé : thèmes retirés, ceux d'hier restent ; tâche rouge
              └─ paramètres de la version en service (ou d'une candidate, cf. promotion)
```

### L'évaluation automatique

Les seuils sont dans [`config/evaluation.yaml`](../config/evaluation.yaml), choisis par l'équipe
d'après les premiers runs (30/11 et 01/12). La tâche `evaluer` (`gazette evaluer`) les applique
au run qui vient de tourner et enregistre sur lui un **verdict** et ses **raisons**
(`runs.verdict`, `runs.raisons`, et un tag `verdict` dans MLflow) :

| Verdict | Quand | Effet |
|---|---|---|
| `accepte` | Aucun seuil franchi | Thèmes publiés |
| `revue` | Un seuil de **dérive** franchi **2 jours de suite** (comparé au dernier run réussi de chacun des jours précédents, heure de Paris) | Thèmes publiés, mais quelqu'un doit regarder : paramètres à revoir, modèle à changer |
| `recale` | Un **seuil dur** franchi : moins de 100 articles, silhouette < 0,20, bruit > 75 %, moins de 8 thèmes, un thème > 20 % des articles | Thèmes du run **retirés de la base** (ils restent dans les artefacts MLflow) ; les thèmes du jour ne changent pas ; la tâche échoue, sans relance |

Pourquoi deux niveaux : la presse change chaque jour et les métriques bougent ; un jour creux
ne doit pas déclencher une revue, mais deux jours de suite hors de l'habitude, si.

**La relecture humaine** : `gazette relire --par Prénom` tire 10 articles au hasard dans les
thèmes du jour, montre leur thème et trois voisins, et demande « bien placé ? » (o / n / passer,
avec un commentaire). Chaque réponse est gardée dans la table `relectures` (qui, quand) ; la
part d'articles bien placés est ajoutée aux métriques du run (`relecture_bien_places`) et dans
MLflow.

```bash
docker compose exec airflow gazette relire --par Kevin
```

### Le registre de versions

Table **`versions_modele`** : une version = un jeu complet de paramètres (tout
`clustering.yaml`, modèle et révision compris), identifié par son empreinte SHA-256.

| Statut | Sens |
|---|---|
| `production` | Celle qui tourne. **Une seule** à la fois (index unique) |
| `candidat` | Nouveaux paramètres en cours d'évaluation |
| `archivee` | A tourné, remplacée |
| `recalee` | Candidate qui n'a pas passé les seuils |

Chaque changement de version en service est une ligne de **`promotions`** : action
(`initialisation`, `promotion`, `retour_arriere`, `recalage`), version, version précédente,
**qui**, quand, motif. Chaque run porte la version qu'il a utilisée (`runs.version`).

**« Quelle version tourne ce matin, et avec quels paramètres ? »** en une requête :

```sql
SELECT version, promue_le, par_qui, parametres FROM version_en_service;
```

ou `docker compose exec airflow gazette modele en-service` ; tout le registre et l'historique :
`gazette modele etat`.

La **v1** a été créée automatiquement au premier run du TD 6 (01/12) avec les paramètres du
TD 5, et rattachée au run `20261201T110815Z-b2db3d` qui les avait produits.

### Le circuit de promotion par la CI

Changer un paramètre, c'est **une PR**, jamais un geste à la main sur la machine :

1. Modifier `config/clustering.yaml` sur une branche.
2. Rafraîchir les **données d'hier** pour la CI (la CI n'a pas accès à notre base) :
   ```bash
   docker compose exec airflow gazette reference exporter --sortie /tmp/reference.json.gz
   docker compose cp airflow:/tmp/reference.json.gz data/evaluation/reference.json.gz
   ```
   Le fichier contient les articles du dernier run publié : id, source, titre et **vecteur**
   (pas les extraits : le dépôt est public). La CI refuse une PR qui change `clustering.yaml`
   sans rafraîchir ce fichier.
3. **La CI** (`test`, étape « Évaluation des paramètres ») regroupe ces vecteurs avec les
   paramètres de la PR et applique les seuils durs : métriques et verdict dans l'onglet
   *Summary* de la CI. **Recalé = CI rouge = merge impossible.**
4. **Le merge promeut** : au run suivant (6 h 40, ou `airflow dags trigger themes_du_jour`), le
   pipeline voit sur `main` des paramètres jamais vus et crée une version **candidate**
   (avec le commit). Le run l'utilise ; acceptée par `evaluer`, elle est **promue**
   (`par_qui = pipeline (merge sur main)`), l'ancienne passe en `archivee`. Recalée, elle est
   marquée `recalee` et la production ne bouge pas.

Garde-fous :
- **seule la branche `main` promeut** : le pipeline lit `.git` dans le dépôt monté ; si la
  machine est sur une autre branche, les paramètres modifiés sont ignorés (une PR non mergée
  n'est jamais mise en service) ;
- **des paramètres déjà connus ne sont jamais repromus automatiquement** : après un retour
  arrière, la config de `main` (= la version retirée) ne revient pas le lendemain ;
- changer de **modèle** d'embeddings : la référence doit être exportée avec le nouveau modèle
  (l'étape 2 le fait : elle calcule les vecteurs manquants), sinon la CI le signale.

### Le retour arrière

Une commande, tracée dans `promotions` :

```bash
docker compose exec airflow gazette modele retour-arriere --par Kevin --motif "pourquoi"
```

Elle remet en service la version qui tournait **juste avant** l'actuelle ; la relancer revient à
l'actuelle (c'est le test demandé). Pour viser une version précise :
`gazette modele promouvoir v1 --par Kevin`. Le run suivant utilise la version remise en service ;
pour l'appliquer tout de suite : `docker compose exec airflow airflow dags trigger themes_du_jour`.

Testé automatiquement (`test_retour_arriere_puis_retour_a_l_actuelle`), et **exécuté pour de
vrai le 01/12/2026**, juste après la promotion de la v2 : retour à la v1, vérification avec
`gazette modele en-service` (v1, `min_samples: 2`, `par_qui: Kevin`), puis retour à la v2.
La trace dans le registre (`gazette modele etat`) :

```
version  statut      promue le (Paris) par                        run / commit
v1       archivee    2026-12-01 16:56  Kevin                      20261201T110815Z-b2db3d / 02c6bb6
v2       production  2026-12-01 16:56  Kevin                      20261201T155450Z-b6884a / 7238996

dernières promotions :
  2026-12-01 16:56  retour_arriere  v2    (avant : v1)  par Kevin  retour à la v2 après le test
  2026-12-01 16:56  retour_arriere  v1    (avant : v2)  par Kevin  test du retour arrière
  2026-12-01 16:54  promotion       v2    (avant : v1)  par pipeline (merge sur main)  run 20261201T155450Z-b6884a : accepte
  2026-12-01 16:06  initialisation  v1    (avant : -)  par initialisation  paramètres de config/clustering.yaml au TD 5
```

### Premier run évalué (01/12, 16 h 06)

Run **`20261201T150617Z-de8e2b`**, version **v1** : 674 articles, 58 thèmes, 42 % de bruit,
silhouette 0,348, plus gros thème 3,7 % → **accepté**. La CI, sur les mêmes articles figés
dans `data/evaluation/reference.json.gz`, retrouve exactement les mêmes métriques.

### Première promotion : `min_samples` 2 → 3 (v2)

Évaluation des deux réglages sur les mêmes données de référence (run `20261201T150617Z-de8e2b`,
684 articles, figées le 01/12 à 16 h 48) :

| `min_samples` | Verdict | Thèmes | Plus gros thème | Bruit | Silhouette |
|---:|---|---:|---:|---:|---:|
| 2 (v1) | accepté | 59 | 3,6 % | 42,4 % | 0,351 |
| **3 (v2)** | **accepté** | **45** | 3,5 % | 53,8 % | **0,412** |

**Promue sans geste manuel** : PR #13 mergée, puis run `20261201T155450Z-b6884a` (01/12,
16 h 54) avec la v2 candidate : **accepté**, 664 articles, 43 thèmes, 54 % de bruit,
**silhouette 0,432** ; la v2 est passée en production, la v1 en `archivee`.

Ce qu'on attend : des thèmes plus denses (silhouette + 0,06), moins de petits thèmes fragiles
(59 → 45), au prix de 11 points de bruit en plus, qui reste sous le seuil de dérive (65 %). À
la relecture, les législatives espagnoles ne forment plus qu'un seul thème dans les plus
grands (« espagne · legislatives · droite »), alors qu'elles étaient coupées en deux le 01/12.

## Pour le TD 6 : qu'est-ce qu'un « bon » regroupement ?

À relire à la main sur deux journées : ce qui est bon, ce qui est absurde, une hypothèse sur
pourquoi. Pistes déjà vues : la part de bruit (~50 %) est-elle trop haute ? La silhouette (~0,35)
est-elle un bon juge pour des sujets de presse ? Un thème « fourre-tout » se repère-t-il à sa taille
ou à ses mots-clés ?
