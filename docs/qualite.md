# Qualité des données brutes : ce qui n'a rien à faire dans la gazette

Relevé du 30/11/2026 sur les **480 items** de `articles_bruts/` (11 sources, premières heures de
collecte). Objectif : préparer le nettoyage et le contrôle qualité du TD 4. Les dix items
ci-dessous sont réels ; pour chacun, on indique pourquoi l'écarter et une règle qui l'attraperait.

## Dix items à écarter

| # | Source | Titre (tel que collecté) | Problème | Règle de filtrage possible |
|---|---|---|---|---|
| 1 | Le Progrès | `Vidéo. $content.TitleNoTags` | **Titre cassé** : variable d'un gabarit non remplie côté éditeur | Rejeter un titre qui contient `$`, `{{`, `}}` ou `TitleNoTags` |
| 2 | Dernières Nouvelles d'Alsace | `Vidéo. $content.TitleNoTags` | Même titre cassé, sur une autre source du même groupe (EBRA) | Idem |
| 3 | L'Humanité | « ÇA IRA ! contre l'extrême droite : avec Ali Rabeh et Maboula Soumahoro » | **Autopromotion** : le résumé annonce « l'intégrale (réservée à nos abonnés) » d'une émission maison | Rejeter un résumé qui contient « réservé(e) à nos abonnés », « découvrez l'intégrale » |
| 4 | L'Humanité | « … notre programme télé et podcast de la semaine » | **Programme télé** : recommandations de la rédaction, pas une actualité | Rejeter les titres avec « programme télé », « à voir ce soir » ; rubrique `/medias/` à surveiller |
| 5 | La Dépêche du Midi | « La Dépêche du Midi lance son espace jeux : à vos neurones, prêts, jouez ! » | **Jeux et autopromotion** (belote, mots croisés, sudoku), et **publié le 16/10/2025** : resté plus d'un an dans le flux | Règle des moins de 24 h sur `publie_le` ; mots « jeux », « sudoku », « mots croisés » |
| 6 | Nice-Matin | « Combats UFC, PFL : décembre s'annonce explosif, RMC Sport casse son prix à -50 % jusqu'à ce soir » | **Contenu commercial** : promotion d'un abonnement, rubrique `/guide-conso/` | Rejeter la rubrique `guide-conso` et les titres avec « -50 % », « casse son prix », « code promo », « bon plan » |
| 7 | Le Figaro | « Approuvez-vous le projet d'alliance des droites en Espagne ? » | **Sondage des lecteurs**, et **résumé vide** : rien à résumer, pas un article | Rejeter un résumé vide ; titres qui commencent par « Approuvez-vous », « Êtes-vous pour » |
| 8 | La Croix | « Qu'est-ce que l'Avent ? » | **Fiche intemporelle** (rubrique `/Definitions/`, lien daté de 2019) republiée à l'approche de la fête | Rejeter la rubrique `Definitions` ; comparer l'année du lien à `publie_le` |
| 9 | La Dépêche du Midi | « CARTE. Prix des carburants : tarifs, stations et bornes de recharge… » | **Page de service** mise à jour en continu, **publiée le 17/09/2026** : pas une actualité du jour | Règle des moins de 24 h ; préfixes « CARTE. », « INFOGRAPHIE. » à surveiller |
| 10 | Le Dauphiné libéré | « Entreprises. L'innovation en santé renforcée, … : l'actu en bref » | **Page recyclée** : le lien date du 22/10/2026 et parle d'autre chose (« belambra-recrute… »), mais `publie_le` dit 30/11 ; c'est aussi un agrégat de brèves | Comparer la date du lien à `publie_le` ; titres qui finissent par « l'actu en bref » |

## Autres constats, utiles pour le TD 4

- **Doublons entre sources du même groupe.** Le Progrès, Le Dauphiné libéré et les DNA (groupe
  EBRA) publient souvent **le même article** : 15 titres identiques relevés entre ces trois sources,
  par exemple « Rénovation : les 5 signaux d'alerte… » chez Le Progrès et Le Dauphiné. Notre clé
  anti-doublon `(source, lien)` ne les fusionne pas, et c'est voulu au stade brut. Au regroupement
  par thèmes, il faudra les compter comme **un seul article** (titre normalisé identique) pour ne
  pas gonfler un thème.
- **Contenus « magazine » et conseils pratiques**, sans lien avec l'actualité du jour : rubriques
  `magazine-immobilier`, `magazine-automobile` (« Comment optimiser l'autonomie de votre voiture
  électrique en hiver ? »). À exclure ou à mettre à part.
- **Pages « EN DIRECT ».** Leur titre change au fil de la journée pour un même lien (Le Monde,
  Le Figaro, Libération, La Dépêche). Au stade brut, on garde la première version ; au nettoyage,
  il faudra soit garder la plus récente, soit les signaler.
- **Contenus people et intimes** (rubriques `celebrites`, `lifestyle`) : à exclure d'une revue de
  presse d'actualité, ou à classer à part.
- **`rubrique` souvent vide** : La Croix ne donne aucune catégorie à ses items. Le regroupement par
  thèmes ne pourra pas compter sur ce champ seul.
- **Articles anciens** : La Dépêche et Le Figaro gardent des articles de plusieurs mois dans leur
  flux (le 19/08/2026 pour Le Figaro). La règle des moins de 24 h est indispensable.

## Pistes de règles pour le TD 4

1. `publie_le` absent ou de plus de 24 h → écarté de l'édition du jour.
2. Titre vide, de moins de 15 caractères, ou contenant un reste de gabarit (`$`, `{{`) → écarté.
3. Résumé vide → signalé ; écarté si le titre est une question aux lecteurs.
4. Rubriques ou segments d'URL exclus : `guide-conso`, `Definitions`, `celebrites`, `magazine-*`,
   `videos` (à affiner).
5. Mots-clés d'autopromotion et de commerce : « réservé à nos abonnés », « code promo », « -50 % »,
   « programme télé », « jeux », « sudoku ».
6. Doublons entre sources : même titre normalisé → un seul article au regroupement.
7. Chaque règle produit un **compteur** (items écartés par règle et par source), pour vérifier
   qu'elle n'écarte pas d'articles légitimes.

---

# Les règles d'exclusion (TD 4)

Les règles vivent dans [`src/gazette/regles.toml`](../src/gazette/regles.toml), un fichier lisible
(regex, listes de rubriques, seuils), et non dans un modèle. Elles sont évaluées **dans l'ordre** :
la première qui s'applique donne la raison du rejet, gardée dans la table `rejets`. Chacune a un
identifiant stable pour que le rapport compte par règle. Pour chaque règle, un test vérifie un cas
écarté et un cas proche qui doit rester gardé (`tests/test_regles.py`).

| Règle | Ce qu'elle écarte | Pourquoi | Exemple réel |
|---|---|---|---|
| `R01_titre_vide` | Titre vide, de moins de 15 caractères, ou reste de gabarit (`$`, `{{`) | Sans titre lisible, rien à regrouper ni à afficher | `Vidéo. $content.TitleNoTags` (Le Progrès, DNA) |
| `R02_date_future` | Publié plus d'une heure après la collecte | Erreur de l'éditeur, fausserait la fraîcheur | — (aucun cas relevé) |
| `R03_sans_date` | Aucune date de publication | Impossible de vérifier les 24 h | — (aucun cas relevé) |
| `R04_trop_vieux` | Publié plus de 24 h avant la collecte | La gazette ne parle que du jour | Espace jeux de La Dépêche, publié 410 jours avant |
| `R05_rubrique_exclue` | Rubriques `guide-conso`, `definitions`, `celebrites`, `magazine-*`… | Service, conseil, people : pas d'actualité | « RMC Sport casse son prix à -50 % » (guide-conso) |
| `R06_publi` | Publi-reportage, contenu partenaire ou sponsorisé | Payé par un annonceur | — (aucun cas relevé) |
| `R07_autopromo` | « Réservé à nos abonnés », « découvrez l'intégrale », newsletter | Le journal parle de lui-même | « Ça Ira ! » de L'Humanité |
| `R08_commercial` | `-50 %`, code promo, bon plan, black friday | Publicité déguisée | — (attrapé avant par R05) |
| `R09_horoscope` | Horoscope, astrologie | Divertissement | — (aucun cas relevé) |
| `R10_programme_tv` | Programme télé, « à voir ce soir » | Guide de programmes | « … notre programme télé et podcast de la semaine » |
| `R11_jeux` | Jeux-concours, sudoku, mots croisés, belote | Divertissement | — (attrapé avant par R04) |
| `R12_sondage` | « Approuvez-vous… », « Êtes-vous pour… » | Vote en ligne, rien à résumer | Le Figaro, alliance des droites en Espagne |
| `R13_doublon_exact` | Même titre normalisé qu'un article déjà gardé | Dépêche reprise par plusieurs titres | 15 reprises Le Progrès / Le Dauphiné / DNA |
| `R14_doublon_proche` | Titre à 70 % de mots communs (indice de Jaccard) | Même article à deux mots près | « Rima Hassan condamnée… » repris par 6 titres |

Le dédoublonnage compare aussi aux articles gardés lors des passages précédents (fenêtre de 48 h),
et ne juge pas les titres de moins de 5 mots (trop courts pour comparer). En cas de doublon, on
garde le premier collecté.

## Journal des ajustements

| Date | Règle | Changement | Pourquoi |
|---|---|---|---|
| 30/11/2026 | `R14_doublon_proche` | Seuil de Jaccard 0,8 → **0,7** | À 0,8, « même titre à deux mots près » passait (2 mots remplacés sur 12 donnent 0,71). Sur les 664 items réels, 0,7 attrape 3 vrais doublons de plus et un cas limite : deux bulletins météo de Nice-Matin, l'un pour le Var et l'autre pour les Alpes-Maritimes. Cas limite accepté, à surveiller dans les rapports. |
| 30/11/2026 | normalisation des titres | Ponctuation retirée **avant** les accents | L'apostrophe typographique `’` collait les mots (« l’heure » → « lheure »), et deux titres identiques n'étaient pas reconnus comme doublons. Trouvé par un test. |

## Premier passage sur les données réelles (30/11/2026)

680 items entrés, 604 gardés, **76 rejetés (11 %)** : `R13_doublon_exact` 23, `R04_trop_vieux` 22,
`R14_doublon_proche` 18, `R05_rubrique_exclue` 8, puis 1 ou 2 pour les autres. Le Progrès est la
source la plus rejetée (43 %), presque uniquement pour des doublons avec Le Dauphiné et les DNA.

# Le rapport de qualité

À chaque passage, `gazette nettoyer` réécrit `rapports/qualite-YYYY-MM-DD.md` (cumul de la journée,
en heure de Paris) : items entrés, gardés, rejetés ; les cinq rejets les plus fréquents (règle et
source) ; les rejets par règle, avec leur part des rejets et des entrés et un exemple ; le taux de
rejet par source, avec un ⚠️ au-dessus de 80 %. Une règle trop gourmande se voit à sa part des
entrés et à ses exemples ; une source abîmée, à son taux de rejet.

# Les contrôles de qualité

Ce ne sont pas des tests de code (ceux-là tournent en CI sur des fixtures) : ce sont des **faits
vérifiés sur les vraies données**, par la tâche Airflow `controler`, après chaque passage.
**Assertions maison en SQL**, plutôt qu'un outil dédié (Great Expectations, Soda) : six faits
simples, lisibles et testés, sans dépendance lourde ni configuration à part.

| Fait | Vrai si… |
|---|---|
| `aucune_date_future` | aucun article propre daté de plus d'une heure après son traitement |
| `aucun_titre_vide` | aucun article propre au titre de moins de 15 caractères ou à reste de gabarit |
| `aucun_encodage_casse` | aucun article propre avec `Ã©`, `â€™`… |
| `taux_rejet_source` | aucune source (au moins 5 items sur 24 h) rejetée à plus de **80 %** |
| `collecte_recente` | une collecte a réussi dans les **90 dernières minutes** |
| `articles_recents` | au moins un article propre publié dans les dernières 24 h |

Les seuils sont dans la section `[controles]` de `regles.toml`. Chaque résultat est écrit dans la
table `controles`, et chaque chiffre dans la table `metriques` (lue par la supervision au TD 8).

**L'alerte.** Quand un fait **devient** faux, un mail part aux membres de l'équipe (et un webhook
Discord ou Slack s'il est configuré) ; quand il redevient vrai, un message « rétabli » part aussi.
Tant qu'il reste faux, on ne répète pas l'alerte toutes les 30 minutes, mais la tâche `controler`
reste rouge dans Airflow. Destinataires et compte d'envoi sont dans le fichier `.env`, jamais commité
(modèle : `.env.example`).

## Alerte déclenchée pour de vrai (30/11/2026, 22 h 56)

Pour vérifier toute la chaîne, le seuil `taux_rejet_source_max` a été forcé à 30 % le temps d'un
contrôle (`GAZETTE_TAUX_REJET_MAX=0.3 gazette controler`). Le Progrès, rejeté à 43 % à cause des
doublons EBRA, a fait passer le fait `taux_rejet_source` à **faux** : le mail 🔴 est parti aux deux
destinataires de l'équipe, et la commande a fini en erreur (la tâche Airflow passe au rouge). Au
contrôle suivant, avec le seuil normal de 80 %, le fait est redevenu vrai et le mail 🟢 « rétabli »
est parti. Les trois états sont dans la table `controles`.
