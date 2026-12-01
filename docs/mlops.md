# MLOps : regroupement par thèmes (TD 5)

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
HDBSCAN, nommage). Chaque run copie ce fichier dans ses paramètres tracés. **Changer un paramètre,
c'est modifier ce fichier** (dans une PR) : le run suivant le trace, et on peut le comparer aux
précédents dans MLflow.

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

## Pour le TD 6 : qu'est-ce qu'un « bon » regroupement ?

À relire à la main sur deux journées : ce qui est bon, ce qui est absurde, une hypothèse sur
pourquoi. Pistes déjà vues : la part de bruit (~50 %) est-elle trop haute ? La silhouette (~0,35)
est-elle un bon juge pour des sujets de presse ? Un thème « fourre-tout » se repère-t-il à sa taille
ou à ses mots-clés ?
