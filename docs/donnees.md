# Dictionnaire de données

Les données de La gazette vivent à deux endroits :

- **les items bruts**, un fichier JSON par article collecté, dans [`articles_bruts/`](#items-bruts--articles_bruts) ;
- **la base PostgreSQL `gazette`**, dont le schéma est décrit par les migrations versionnées de
  [`src/gazette/migrations/`](../src/gazette/migrations), appliquées dans l'ordre par `gazette migrate`
  (ou automatiquement par le service Compose `migrate`).

## Table `sources`

Une ligne par source de [`sources.csv`](../sources.csv). Remplie par `gazette sources sync` ;
l'état de chaque source (réussites, échecs, sommeil, ETag) est tenu par le collecteur.
Migration : `002_sources.sql`.

| Colonne | Type | Rempli par | Sens |
|---|---|---|---|
| `nom` | texte, clé primaire | CSV | Nom du titre de presse, ex. `La Croix` |
| `type` | texte, obligatoire | CSV | `PQR` (presse quotidienne régionale) ou `PQN` (nationale) |
| `region` | texte | CSV | Région couverte, ex. `Occitanie` ; `National` pour la PQN |
| `url_flux` | texte, obligatoire | CSV | Adresse du flux RSS/Atom : premier mot de la colonne `acces` du CSV |
| `actif` | booléen, défaut `true` | CSV + collecteur | La source est-elle collectée ? `false` si `collecte = non` dans le CSV ou si elle est en sommeil |
| `derniere_reussite` | date-heure UTC | collecteur | Dernier passage réussi (y compris une réponse 304) |
| `derniere_tentative` | date-heure UTC | collecteur | Dernier passage, réussi ou non |
| `echecs_consecutifs` | entier ≥ 0, défaut `0` | collecteur | Nombre d'échecs d'affilée ; remis à 0 à la première réussite |
| `derniere_erreur` | texte | collecteur | Message de la dernière erreur, ex. `ErreurTransitoire: HTTP 503` ; vidé après une réussite |
| `en_sommeil_depuis` | date-heure UTC | collecteur | Date de mise en sommeil ; vide si la source est éveillée |
| `etag` | texte | collecteur | Dernier en-tête `ETag` reçu, renvoyé dans `If-None-Match` |
| `last_modified` | texte | collecteur | Dernier en-tête `Last-Modified` reçu, renvoyé dans `If-Modified-Since` |

**Règles :**
- `type` vaut `PQR` ou `PQN` : toute autre valeur est refusée par la base (contrainte `CHECK`).
- **Un échec, c'est un passage raté après les reprises.** Une erreur passagère (HTTP 408, 425,
  429, 500, 502, 503, 504, timeout, connexion refusée) est d'abord réessayée : **3 tentatives** en
  tout, avec une attente de **2 s puis 4 s**, ou le temps demandé par le serveur (`Retry-After`),
  plafonné à 60 s. Une erreur définitive (404, 403, 410, flux illisible) compte tout de suite.
- Une source passe à `actif = false` après **3 échecs consécutifs**, et `en_sommeil_depuis` est
  alors renseigné. Elle n'est plus collectée jusqu'à ce que quelqu'un la réveille à la main avec
  `gazette sources reactiver NOM`, qui remet `actif = true`, `echecs_consecutifs = 0` et vide
  `en_sommeil_depuis`. Une seule réussite avant le seuil remet le compteur à 0.
- **Une coupure réseau de la machine ne compte pas.** Avant chaque passage, et après chaque erreur
  de connexion, le collecteur vérifie que la machine a du réseau : au moins un des noms de domaine
  des sources doit se résoudre. Sinon (Mac en veille, Wi-Fi coupé), le passage s'arrête **sans
  compter d'échec** à personne et sans ligne dans `collectes` ; `gazette collecter` sort avec le
  code 1 et le journal note `reseau_indisponible`. Le 01/12, avant cette règle, une nuit de veille
  avait endormi les 11 sources (`Name or service not known`), qu'il avait fallu réveiller à la main.
- `actif = false` sans `en_sommeil_depuis` : la source est exclue par `collecte = non` dans le CSV,
  elle n'est pas en sommeil.
- Une resynchronisation du CSV met à jour `type`, `region` et `url_flux`, mais **ne réveille jamais**
  une source en sommeil et ne touche pas aux colonnes tenues par le collecteur.
- `etag` et `last_modified` sont stockés **tels que reçus** (`W/` et guillemets compris) : le serveur
  doit les retrouver à l'identique pour répondre 304. `last_modified` est donc du texte, pas une date.
- Les dates sont en `TIMESTAMPTZ` et comparées en UTC.

## Table `collectes`

Une ligne par source et par passage du collecteur. Sert à répondre à « combien d'articles par source,
et lesquelles ont dormi ? ». Migration : `003_collectes.sql`.

| Colonne | Type | Sens |
|---|---|---|
| `id` | entier auto-incrémenté, clé primaire | Numéro du passage |
| `source` | texte, référence `sources(nom)` | Source collectée ; supprimer une source supprime son historique |
| `debut` | date-heure UTC, obligatoire | Début du passage pour cette source |
| `statut` | texte, obligatoire | Issue du passage (voir ci-dessous) |
| `http` | entier | Code HTTP de la dernière tentative (200, 304, 503…) ; vide si aucune réponse (timeout, connexion refusée) |
| `recus` | entier, défaut `0` | Items lus dans le flux |
| `ecrits` | entier, défaut `0` | Items nouveaux, écrits dans `articles_bruts/` |
| `ignores` | entier, défaut `0` | Items déjà présents, donc pas réécrits |
| `duree_ms` | entier, défaut `0` | Durée du passage pour cette source, en millisecondes |
| `erreur` | texte | Message d'erreur si le passage a échoué |

**Valeurs de `statut` :**

| Statut | Sens |
|---|---|
| `ok` | Flux lu, items traités |
| `non_modifie` | Le serveur a répondu 304 : rien de nouveau depuis le dernier passage |
| `echec` | Erreur après les reprises ; `echecs_consecutifs` augmente (journal en WARNING) |
| `sommeil` | L'échec qui a fait passer la source en sommeil : journal en **ERROR**, et `gazette collecter` sort avec le code 1 pour que quelqu'un le voie |

Une source déjà endormie n'est plus contactée : elle n'apparaît plus dans `collectes` jusqu'à son réveil.

**Règle :** `ecrits + ignores = recus`. Les items ignorés sont les doublons, déjà écrits lors d'un
passage précédent.

## Table `schema_migrations`

Une ligne par migration appliquée. Créée par `gazette migrate` lui-même.

| Colonne | Type | Sens |
|---|---|---|
| `version` | texte, clé primaire | Nom du fichier sans `.sql`, ex. `002_sources` |
| `appliquee_le` | date-heure UTC | Date d'application |

**Règles :**
- Les migrations s'appliquent dans l'ordre de leur numéro, chacune une seule fois. Relancer
  `gazette migrate` sur une base à jour ne fait rien.
- **Une migration mergée ne se modifie plus jamais.** Pour changer le schéma, on ajoute un nouveau
  fichier (`004_…sql`).

## Table `articles_propres`

Les articles gardés par le nettoyage (TD 4), normalisés. Migration : `004_articles_propres.sql`.

| Colonne | Type | Sens |
|---|---|---|
| `id` | texte, clé primaire | Même `id` que l'item brut (empreinte de `(source, lien)`) |
| `source` | texte, référence `sources(nom)` | Titre de presse |
| `lien` | texte | Lien normalisé vers l'article sur le site de l'éditeur |
| `titre` | texte, non vide | Titre nettoyé (HTML retiré, entités décodées, encodage réparé) |
| `resume` | texte, 300 caractères au plus | Extrait nettoyé et borné |
| `publie_le` | date-heure UTC, obligatoire | Date de publication |
| `recupere_le` | date-heure UTC | Date de la collecte |
| `rubrique` | texte | Première catégorie du flux, souvent vide (La Croix) |
| `titre_normalise` | texte | Forme de comparaison (minuscules, sans accents ni ponctuation), pour les doublons |
| `fichier_brut` | texte | Chemin de l'item brut, relatif à `articles_bruts/` : **traçabilité** |
| `traite_le` | date-heure UTC | Passage de nettoyage qui l'a gardé |

## Table `rejets`

Les items écartés, avec la règle qui les a écartés (cf. `docs/qualite.md`). Migration : `004`.

| Colonne | Sens |
|---|---|
| `id`, `source`, `lien`, `titre`, `publie_le`, `fichier_brut`, `traite_le` | Comme dans `articles_propres` |
| `regle` | Identifiant de la règle, ex. `R13_doublon_exact` |
| `detail` | Pourquoi, ex. « même titre que Le Progrès (4e1d…) », « publié 410 j avant la collecte » |

Chaque item brut traité est dans **une seule** des deux tables ; relancer le nettoyage ne traite
rien deux fois (un item dont l'`id` est déjà présent est ignoré).

## Tables `controles` et `metriques`

Migration : `005_controles.sql`. Écrites après chaque passage.

- `controles` : `verifie_le`, `fait`, `ok`, `valeur`, `seuil`, `message`, pour chaque fait vérifié
  (cf. `docs/qualite.md`). Sert à l'historique et à n'alerter qu'au moment où un fait devient faux.
- `metriques` : `mesure_le`, `nom`, `valeur`, `etiquettes` (JSON). Noms : `nettoyage_entres`,
  `nettoyage_gardes`, `nettoyage_rejetes`, `nettoyage_illisibles`, `nettoyage_duree_ms`,
  `nettoyage_rejets` (étiquette `regle`), `nettoyage_entres_source` et `nettoyage_rejets_source`
  (étiquette `source`), `controle_<fait>` (étiquette `ok`). Lues par la supervision au TD 8.

## Tables du regroupement par thèmes (TD 5)

Migration : `006_themes.sql`. Détails et requêtes : [mlops.md](mlops.md).

| Table | Une ligne par… | Colonnes clés |
|---|---|---|
| `embeddings` | article et version de modèle | `article_id`, `modele`, `revision`, `vecteur` (384 réels), `calcule_le` |
| `runs` | exécution du regroupement | `run_id`, `mlflow_run_id`, `statut`, fenêtre, `nb_articles`, `hash_entree`, `modele`, `revision`, `parametres`, `metriques`, `artefacts`, `erreur` |
| `themes` | thème produit par un run | `run_id`, `numero` (1 = le plus gros), `nom`, `mots_cles`, `taille` |
| `articles_themes` | article d'un run | `run_id`, `article_id`, `theme_id` (vide = bruit), `probabilite` |

La vue **`themes_du_jour`** donne les thèmes du dernier run réussi. Les anciennes tables `themes`
et `article_theme` de la migration 001, jamais remplies, sont remplacées par la migration 006.

## Tables prévues

`articles`, `editions`, `themes` et `article_theme` (migration `001_schema_initial.sql`) viennent de
la note de cadrage. `articles_propres` remplace `articles` pour les articles nettoyés ; `editions`,
`themes` et `article_theme` seront remplies au regroupement par thèmes (TD 5).

## Items bruts : `articles_bruts/`

Un fichier JSON par article collecté, produit par `gazette.flux` (lecture du flux) et écrit par
`gazette.stockage` :

```
articles_bruts/<source>/<id>.json        ex. articles_bruts/la-croix/0781da1bec0e01cf47d817c726168195.json
```

`<source>` est le nom de la source sans accents ni espaces (`L'Humanité` → `l-humanite`).
Le contenu du dossier n'est **jamais commité** (`.gitignore`) : seul `articles_bruts/.gitkeep` l'est.

### Les champs

| Champ | Type | Sens | Exemple |
|---|---|---|---|
| `id` | texte, 32 caractères | Empreinte SHA-256 de `(source, lien)` : identifie l'item et nomme le fichier | `0781da1bec0e01cf47d817c726168195` |
| `source` | texte | Nom de la source, tel que dans `sources.csv` | `La Croix` |
| `lien` | texte | Lien de l'article, **normalisé** (voir plus bas) | `https://www.la-croix.com/religion/…-20261129` |
| `titre` | texte | Titre nettoyé : HTML retiré, entités décodées | `« Vous êtes un trésor ! » : une vibrante lettre…` |
| `resume` | texte, 300 caractères au plus | Extrait nettoyé, coupé sur une fin de mot avec « … » ; vide si le flux n'en donne pas | `Ce livre, Lettre aux grands-parents…` |
| `publie_le` | date-heure ISO 8601, UTC, ou `null` | Date de publication donnée par le flux (`pubDate` en RSS, `published` ou `updated` en Atom) | `2026-11-29T14:55:48+00:00` |
| `recupere_le` | date-heure ISO 8601, UTC | Date de la collecte qui a écrit l'item | `2026-11-30T12:44:12.466567+00:00` |
| `rubrique` | texte ou `null` | Première catégorie de l'item | `Politique` |
| `payload` | objet | Champs bruts du flux, **tels que reçus mais filtrés** (voir plus bas) | `{"format": "rss20", "title": …}` |

### La règle anti-doublon

- La clé naturelle d'un item est **`(source, lien normalisé)`**. `id` en est l'empreinte, et le fichier
  porte ce nom.
- Un item dont le fichier existe déjà **n'est ni réécrit ni écrasé** : il est compté comme « ignoré ».
  Deux passages de suite sur le même flux n'écrivent donc rien la seconde fois.
- Le `guid` du flux n'est **pas** utilisé comme clé : il n'est pas fiable partout. Chez L'Humanité, par
  exemple, il vaut `https://www.humanite.fr/?p=4001843`, sans rapport avec le lien de l'article.
- L'écriture passe par un fichier temporaire (`.tmp-…`), puis un lien exclusif vers le nom final :
  un fichier présent est toujours complet, et deux collectes simultanées ne peuvent pas écrire le même item.

### La normalisation du lien

Pour qu'un même article donne toujours le même lien, donc le même `id` :

- espaces autour retirés ;
- schéma et domaine en minuscules (`HTTPS://Exemple.TEST` → `https://exemple.test`) ;
- fragment retiré (`#haut`) ;
- paramètres de suivi retirés : ceux qui commencent par `utm_` ou `at_`, et `xtor`, `fbclid`, `gclid` ;
- **les autres paramètres sont gardés** (`?id=42`) : ils peuvent désigner l'article.

### Ce que contient `payload`

Une **liste blanche** de champs du flux, recopiés tels que reçus (HTML et dates d'origine compris) :

| Champ | Sens |
|---|---|
| `format` | Format du flux détecté : `rss20`, `atom10`… |
| `title` | Titre d'origine, HTML compris |
| `link` | Lien d'origine, avant normalisation |
| `id` | `guid` (RSS) ou `id` (Atom) |
| `published`, `updated` | Dates d'origine, en texte, avec leur fuseau |
| `summary` | Extrait d'origine, HTML compris, limité à 2 000 caractères |
| `categories` | Toutes les catégories de l'item |

**Tout le reste est écarté**, en particulier :

| Écarté | Pourquoi |
|---|---|
| `content`, `content:encoded`, `body` | Peuvent contenir l'article entier : on ne garde jamais le texte intégral |
| `author`, `dc:creator` | Nom du journaliste : donnée personnelle |
| `media:content`, `enclosure` | Images : droits sur l'image, et inutiles à la gazette |
| `comments` | Commentaires : données personnelles, hors périmètre |

### Les items ignorés et les flux illisibles

- Un item **sans lien ou sans titre** n'est pas écrit.
- Un contenu qui n'est pas un flux RSS/Atom (page d'erreur HTML, page anti-robots « Loading », réponse vide)
  lève `FluxIllisible` : aucun item n'est écrit, et le collecteur compte un échec.

## Contrat de données

**Ce qu'on stocke.** Uniquement ce qu'on a le droit de republier : titre, extrait court (300
caractères au plus), lien vers l'article, date, source et rubrique. **Ce qu'on ne stocke jamais** :
le texte intégral (`content`, `content:encoded`, `body`), les noms d'auteurs (`author`,
`dc:creator`), les images (`media:*`, `enclosure`), les commentaires. Aucune donnée personnelle.

**Fraîcheur.** Une collecte toutes les 30 minutes (Airflow) ; le nettoyage et les contrôles
suivent dans le même passage. Une édition ne contient que des articles publiés depuis moins de
24 h (`R04_trop_vieux`). Le contrôle `collecte_recente` alerte après 90 minutes sans collecte réussie.

**Rétention.**

| Données | Durée | Ensuite |
|---|---|---|
| Items bruts (`articles_bruts/`) | **90 jours** | supprimés |
| `rejets` | **30 jours** | supprimés (le rapport du jour en garde la trace chiffrée) |
| `articles_propres` | **1 an** | supprimés |
| Éditions (TD 5 et suivants) | **1 mois** en ligne | déplacées vers un stockage froid (archive compressée), puis supprimées à 1 an |
| `controles`, `metriques`, `collectes` | **1 an** | supprimés |
| `runs`, `themes`, `articles_themes` | **1 an** | supprimés ; les runs restent aussi dans MLflow |
| `embeddings` | tant que l'article propre existe | supprimés avec lui (clé étrangère) |
| Rapports de qualité (`rapports/`) | **1 an** | supprimés |

La purge sera automatisée par une tâche Airflow quotidienne (prévue avec la mise en production).

**Traçabilité.** D'un article propre ou d'un rejet, on retrouve l'item brut
(`articles_bruts/<fichier_brut>`), donc ce que la source a publié et quand on l'a collecté, et la
source dans la table `sources`. D'un rejet, on sait quelle règle l'a écarté et pourquoi (`regle`,
`detail`).
