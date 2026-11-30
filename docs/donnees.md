# Dictionnaire de données

Base PostgreSQL `gazette`. Le schéma est décrit par les migrations versionnées de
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
- Une source passe à `actif = false` après **3 échecs consécutifs**, et `en_sommeil_depuis` est
  alors renseigné. Elle n'est plus collectée jusqu'à ce que quelqu'un la réveille à la main.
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
| `http` | entier | Code HTTP reçu (200, 304, 503…) ; vide si aucune réponse (timeout, connexion refusée) |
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
| `echec` | Erreur ; `echecs_consecutifs` augmente |
| `sommeil` | L'échec qui a fait passer la source en sommeil |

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

## Tables prévues

`articles`, `editions`, `themes` et `article_theme` (migration `001_schema_initial.sql`) viennent de
la note de cadrage. Elles seront décrites ici quand elles seront remplies, à partir du TD 4.

## À venir : `articles_bruts/`

Les items bruts collectés (étape 3 du TD 3) seront décrits ici : un fichier JSON par item, ses champs
(`id, source, lien, titre, resume, publie_le, recupere_le, rubrique, payload`) et la règle anti-doublon
sur `(source, lien)`.
