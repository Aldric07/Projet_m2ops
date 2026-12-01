# Fiche modèle : regroupement des articles par thèmes

## Ce que fait le modèle

Chaque matin, il range les articles de presse des **dernières 24 h** en **thèmes d'actualité**
(« l’affaire Sarkozy », « la grève », « la guerre en Ukraine »…), donne à chaque thème un nom fait de ses
mots-clés, et laisse de côté (« bruit ») les articles qui ne rejoignent aucun sujet commun. Les
thèmes du jour alimentent la gazette (TD 7).

Ce n'est **pas** un modèle entraîné par nous : c'est une chaîne de trois briques, sans
fine-tuning.

| Brique | Choix | Version |
|---|---|---|
| Vecteurs | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, titre + extrait → 384 dimensions, normalisés | révision Hugging Face `e8f8c211…` épinglée ; licence Apache 2.0 ; CPU |
| Regroupement | HDBSCAN (scikit-learn) : trouve seul le nombre de thèmes, accepte le bruit | `min_cluster_size` 3, `min_samples` 2, `eom` |
| Nommage | c-TF-IDF : mots fréquents dans le thème et rares ailleurs ; nom = 3 premiers | 6 mots-clés |

Paramètres complets : [`config/clustering.yaml`](../config/clustering.yaml). La version qui tourne
est celle que le registre marque `production` : `SELECT * FROM version_en_service;`.

## Les données

- **Entrée** : les articles propres (table `articles_propres`, après les règles du TD 4) publiés
  dans les 24 h précédant le run : 11 sources de presse française, nationale et régionale, lues
  dans leurs flux RSS publics. Typiquement 400 à 700 articles par jour.
- **Ce qui est vectorisé** : le titre et l'extrait du flux, pas l'article complet.
- **Traçabilité** : chaque run garde la fenêtre, le nombre d'articles et l'empreinte SHA-256 de
  l'entrée ; les vecteurs sont mis en cache par (article, modèle, révision).
- **Données de référence de la CI** : `data/evaluation/reference.json.gz` (id, source, titre,
  vecteur ; pas d'extraits).

## Les métriques et les seuils

Pas de vérité terrain : on juge sur des métriques internes, des garde-fous et une relecture
humaine. Seuils dans [`config/evaluation.yaml`](../config/evaluation.yaml).

| Métrique | Ce qu'elle dit | Habituel (30/11 – 01/12) | Recalé si | Revue si (2 jours de suite) |
|---|---|---|---|---|
| Nombre d'articles | Assez de matière ? | 380 – 680 | < 100 | — |
| Nombre de thèmes | Granularité | 29 – 58 | < 8 | < 15 |
| Part de bruit | Articles hors thème | 42 – 54 % | > 75 % | > 65 % |
| Silhouette (cosinus, hors bruit) | Thèmes serrés et séparés | 0,34 – 0,35 | < 0,20 | < 0,28 |
| Plus gros thème / articles | Pas de thème « fourre-tout » | 4 – 8 % | > 20 % | — |
| Relecture : part bien placés | Jugement humain sur 10 articles | à mesurer | — | — |

## Limites connues

- **Un même sujet peut être coupé en deux** quand les articles emploient des mots différents :
  le 01/12, les législatives espagnoles ont donné un thème « Sánchez » et un thème « extrême
  droite espagnole ».
- **Environ la moitié des articles reste dans le bruit** : brèves isolées surtout, mais un
  sujet couvert par seulement un ou deux journaux n'apparaît pas.
- **Rattachements faibles** : HDBSCAN peut accrocher un article isolé à un thème avec une
  probabilité basse (0,41 observé) ; la probabilité est gardée dans `articles_themes`.
- **La silhouette se gonfle en jetant des articles dans le bruit** : elle ne se lit qu'avec la
  part de bruit et le nombre de thèmes.
- **Noms de thèmes parfois peu lisibles** (« prix · 1er · change ») : mots-clés, pas phrases.
- **Titre + extrait seulement** : un titre accrocheur ou un extrait vide vectorise mal.
- **Dépend de la machine du pipeline** : Mac en veille à 6 h 40 = run en retard (incident du
  01/12, corrigé : run interrompu clos automatiquement, modèle chargé sans réseau).

## Qui décide d'une promotion

- **Changer de paramètres ou de modèle** : une PR qui modifie `config/clustering.yaml` (et
  rafraîchit la référence), **relue et approuvée par un autre membre de l'équipe** (règle de
  `main`). La CI l'évalue ; recalée, elle ne peut pas être mergée. **Le merge est la décision** ;
  la promotion elle-même est faite par le pipeline, au run suivant, si le run est accepté.
- **Changer un seuil** : PR sur `config/evaluation.yaml`, même règle.
- **Retour arrière** : n'importe quel membre de l'équipe, en cas de thèmes absurdes ou de
  verdict « revue » confirmé, avec `gazette modele retour-arriere --par Prénom --motif "…"` ;
  le nom et le motif sont gardés dans `promotions`. À signaler à l'équipe.

Équipe : Kevin, Yoann, Cheick.
