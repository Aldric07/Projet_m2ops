<!-- Produit le 30/11/2026 à 23 h 33 par : python scripts/comparer_regroupements.py articles_24h.json -->
# Trois approches de regroupement, sur les vrais articles

547 articles propres des dernières 24 h, 11 sources. Mêmes vecteurs pour les trois : `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (révision `e8f8c21`), calculés en 6.9 s sur CPU. Silhouette en distance cosinus, hors bruit (de -1 à 1 : plus c'est haut, plus les groupes sont séparés).

## 1. k-means (k = 60, choisi au meilleur score de silhouette entre 10 et 80)

Il faut lui donner le nombre de groupes. Tout article est forcé dans un groupe, même un fait divers isolé : pas de bruit, mais des groupes « fourre-tout ».

| Thèmes | Taille médiane | Plus grand | Part de bruit | Silhouette | Durée |
|---:|---:|---:|---:|---:|---:|
| 60 | 8 | 36 | 0% | 0.14 | 1.2 s |

Les cinq plus grands thèmes (mots-clés c-TF-IDF, puis trois titres) :

- **sarkozy · nicolas · libyen · financement** (36 articles)
  - DIRECT. Nicolas Sarkozy : l'ancien président reconnu coupable d'association de malfaiteurs, pas de dépôt de mandat immédiat ou différé
  - Affaire des financements libyens : Nicolas Sarkozy reconnu coupable d’association de malfaiteurs
  - Nicolas Sarkozy, une influence politique en sursis
- **francais · salon · bordeaux · compositeur** (30 articles)
  - Documentaire. Les troubles de la digestion passés au crible
  - Isère. Il cache des concerts néonazis derrière des anniversaires : qui est Renaud Mannheim, figure de l’ultra-droite européenne et supporter de l'OL
  - Musique : le rappeur Jul sacré artiste le plus écouté en France pour la 7e année consécutive, Theodora en tête chez les femmes selon Deezer
- **droite · legislatives · espagne · vox** (25 articles)
  - La droite française y va franco sur les élections en Espagne
  - Elections en Espagne : «Libération» a suivi la bascule vers la droite et l’extrême droite
  - Législatives en Espagne : Trump, Salvini et Bardella se réjouissent de la défaite de Sánchez, Macron salue son «engagement européen»
- **budget · recu · defense · dit** (21 articles)
  - Reçu au Vatican par Léon XIV, le chancelier allemand défend l’aide militaire à l’Ukraine
  - Drôme. « Ce sont les économies de toute une vie… » : piégée par un faux Emmanuel Macron, une retraitée perd 40 000 euros
  - Gambsheim. « On aura tout essayé » : Karoline et Stéphane tentent d'avoir un enfant par PMA en Espagne
- **championnat · nations · france · rugby** (18 articles)
  - Une Roquebrunoise remporte le concours Maestro Chef à Monaco
  - Ligue 1. « Talentueux », sens du sacrifice... Au Havre, Tyrese Noubissie, le milieu du Racing Club de Strasbourg, a pris date
  - « Ce soir, nous avons été pauvres » : battu à Clermont, Toulon paie une décompression coupable (40-14)

## 2. HDBSCAN (min_cluster_size = 3, min_samples = 2)

Il trouve seul le nombre de groupes, et laisse dans le bruit les articles qui ne ressemblent à aucun autre.

| Thèmes | Taille médiane | Plus grand | Part de bruit | Silhouette | Durée |
|---:|---:|---:|---:|---:|---:|
| 43 | 4 | 36 | 50% | 0.35 | 0.1 s |

Les cinq plus grands thèmes (mots-clés c-TF-IDF, puis trois titres) :

- **sarkozy · nicolas · libyen · financement** (36 articles)
  - DIRECT. Nicolas Sarkozy : l'ancien président reconnu coupable d'association de malfaiteurs, pas de dépôt de mandat immédiat ou différé
  - Affaire des financements libyens : Nicolas Sarkozy reconnu coupable d’association de malfaiteurs
  - Nicolas Sarkozy, une influence politique en sursis
- **droite · legislatives · espagne · parti** (35 articles)
  - La droite française y va franco sur les élections en Espagne
  - Elections en Espagne : «Libération» a suivi la bascule vers la droite et l’extrême droite
  - Législatives en Espagne : Trump, Salvini et Bardella se réjouissent de la défaite de Sánchez, Macron salue son «engagement européen»
- **fouilles · marion · wagon · disparition** (12 articles)
  - Lot-et-Garonne. Disparition de Marion Wagon : appel à témoins, fouilles, ADN… 30 ans après, comment l'affaire est relancée
  - Affaire Marion Wagon : des fouilles en cours dans le Lot-et-Garonne, trente ans après la disparition de la fillette
  - Lot-et-Garonne. Disparition de Marion Wagon : les gendarmes vont fouiller la propriété « plusieurs jours »
- **championnat · nations · sud · france** (11 articles)
  - « La vraie compétition est dans un an » : pour le XV de France, un premier titre qui en appelle un autre
  - Rugby : au Championnat des nations, les Bleus terrassent l’Afrique du Sud après un final de folie
  - XV de France : après leur victoire en finale face à l'Afrique du Sud, quand aura lieu le prochain match des Bleus ?
- **lisnard · presidentielle · david · centre** (10 articles)
  - Présidentielle 2027 : « La France a besoin de toi », « ta candidature est nécessaire », une trentaine de soutiens de François Hollande l’appellent à se déclarer candidat
  - Présidentielle 2027 : le groupe des députés Libertés, indépendants, outre-mer et territoires rattrapé par ses divisions à cinq mois du scrutin
  - Élections. Sportifs de l'année 2026 : qui pour succéder à Louis Bielle-Biarrey et à Justine Braisaz-Bouchet ?

## 3. Hiérarchique agglomératif (lien moyen, seuil de distance cosinus 0,5)

Il fusionne pas à pas les articles les plus proches tant que la distance reste sous le seuil. Les groupes de moins de 3 articles sont comptés comme bruit.

| Thèmes | Taille médiane | Plus grand | Part de bruit | Silhouette | Durée |
|---:|---:|---:|---:|---:|---:|
| 48 | 4 | 37 | 45% | 0.33 | 0.2 s |

Les cinq plus grands thèmes (mots-clés c-TF-IDF, puis trois titres) :

- **sarkozy · nicolas · libyen · financement** (37 articles)
  - DIRECT. Nicolas Sarkozy : l'ancien président reconnu coupable d'association de malfaiteurs, pas de dépôt de mandat immédiat ou différé
  - Affaire des financements libyens : Nicolas Sarkozy reconnu coupable d’association de malfaiteurs
  - Nicolas Sarkozy, une influence politique en sursis
- **droite · legislatives · espagne · parti** (33 articles)
  - La droite française y va franco sur les élections en Espagne
  - Elections en Espagne : «Libération» a suivi la bascule vers la droite et l’extrême droite
  - Législatives en Espagne : Trump, Salvini et Bardella se réjouissent de la défaite de Sánchez, Macron salue son «engagement européen»
- **finale · france · nations · championnat** (20 articles)
  - Coupe de France de football. 32es de finale : « Un adversaire à prendre au sérieux » pour le FC Annecy, l'OL recevra, l'ASSE et l'OM en déplacement
  - France-Afrique du Sud : Attissogbe l’enchanteur, terrible coup d’arrêt pour Bielle-Biarrey, Twickenham ne fait pas le plein… Coups de cœur et coups de griffe
  - Un derby Riviera FC - AS Monaco, l’OGC Nice pas épargné... Voici le tirage pour les clubs azuréens en 32es de finale de Coupe de France
- **condamnee · konig · condamnes · hassan** (15 articles)
  - 17 années de prison requises contre Émilie König, pour un « djihad par le ventre »
  - Il avait revendiqué l’attentat du 14-Juillet à Nice : Adrien Guihal et six autres djihadistes condamnés à la perpétuité
  - Irak : sept nouveaux jihadistes français condamnés à la perpétuité, dont Adrien Guihal
- **presidentielle · lisnard · david · pen** (12 articles)
  - Présidentielle 2027 : « La France a besoin de toi », « ta candidature est nécessaire », une trentaine de soutiens de François Hollande l’appellent à se déclarer candidat
  - Présidentielle 2027 : le groupe des députés Libertés, indépendants, outre-mer et territoires rattrapé par ses divisions à cinq mois du scrutin
  - Présidentielle 2027 : Édouard Philippe refuse toujours la primaire mais propose un « système de départage » pour la droite et le centre

## Ce qu'on en retient, et le choix

- **k-means** obtient la silhouette la plus basse (0,14) : forcé de ranger chaque article, il crée
  des groupes « fourre-tout » (un documentaire sur la digestion, des concerts néonazis et le
  classement Deezer de Jul dans le même thème). Et il faut fixer k à l'avance, alors que le nombre
  de sujets change chaque jour.
- **HDBSCAN** a la meilleure silhouette (0,35) et des thèmes nets et lisibles (Sarkozy, élections
  en Espagne, l'affaire Marion Wagon, le XV de France). Il laisse la moitié des articles dans le
  bruit : c'est attendu pour la presse, où beaucoup d'articles sont des faits isolés qui n'ont pas
  à former un « thème du jour ».
- **Le hiérarchique** donne des résultats proches de HDBSCAN, mais dépend d'un seuil de distance à
  régler à la main, et il fusionne ici le football et le rugby dans un même thème.

**Choix : HDBSCAN**, paramètres dans `config/clustering.yaml`. Une erreur visible à garder pour le
TD 6 : « Sportifs de l'année 2026 » se retrouve dans le thème « présidentielle », sans doute à cause
du préfixe « Élections. » de son titre.
