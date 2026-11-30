# Les flux : pièges et en-têtes HTTP

Relevés du 30/11/2026, faits avec `curl` et le User-Agent `LaGazetteBot (projet etudiant)`.
Ce document sert de référence pour le collecteur (TD 3) et le nettoyage (TD 4).

## Vue d'ensemble

| Source | Format | Items | ETag | Last-Modified | Cache-Control | 304 obtenu |
|---|---|---|---|---|---|---|
| Le Monde | RSS 2.0 | 16 | non | non | `max-age=0` | — |
| Libération | RSS 2.0 | 50 | faible (`W/…`) | oui | `max-age=52` | oui, avec `If-Modified-Since` ; non avec l'ETag |
| Le Figaro | RSS 2.0 | 20 | faible (`W/…`) | non | `max-age=600` | non (ETag ignoré) |
| La Croix | RSS 2.0 | 50 | oui | oui | — | **oui**, avec l'un ou l'autre |
| L'Humanité | RSS 2.0 (WordPress) | 20 | oui | non | `no-store, max-age=0` | non (ETag ignoré) |
| Sud Ouest | RSS 2.0 | — | non | non | `max-age=600` | — (voir anti-robots ci-dessous) |
| La Dépêche du Midi | RSS 2.0 | 100 | non | non | `no-cache, private` | — |
| Le Progrès | RSS 2.0 (EBRA) | 20 | non | non | `private` | — |
| Dernières Nouvelles d'Alsace | RSS 2.0 (EBRA) | 20 | non | non | `private` | — |
| Nice-Matin | RSS 2.0 | 50 | non | non | `max-age=60` | — |
| Le Dauphiné libéré | RSS 2.0 (EBRA) | 20 | non | non | `private` | — |

## Ce qu'on en tire pour le collecteur

1. **Requêtes conditionnelles quand c'est possible, sans compter dessus.** On stocke l'`ETag` et le
   `Last-Modified` reçus et on les renvoie (`If-None-Match`, `If-Modified-Since`), tels quels, `W/` et
   guillemets compris. Une réponse 304 est une réussite sans nouvel item. En pratique, seules
   La Croix et Libération répondent 304 : les autres renvoient tout le flux à chaque fois.
2. **Le dédoublonnage par `(source, lien)` est indispensable.** Comme presque tous les flux sont
   retéléchargés en entier, chaque passage revoit les mêmes articles.
3. **Collecte toutes les 30 min.** Le `max-age` le plus long est de 10 min (Le Figaro, Sud Ouest) et
   L'Humanité annonce elle-même une mise à jour horaire (`sy:updatePeriod = hourly`). Plus souvent
   ne servirait à rien ; moins souvent ferait rater des articles sur les flux courts.
4. **Une source à la fois.** Le Progrès, DNA et Le Dauphiné passent par la même infrastructure
   (groupe EBRA, mêmes en-têtes) : pas de requêtes en parallèle vers un même éditeur.
5. **Dates en UTC.** La Dépêche publie en `+0100`, L'Humanité en `+0000` : tout est converti en UTC
   avant la règle des moins de 24 h.

## Pièges observés

### L'Humanité
- `dc:creator` (nom du journaliste) : donnée personnelle, **écartée**.
- `media:content` (image) : **écartée**.
- `description` contient des entités HTML (`&nbsp;`) : **nettoyage** puis **troncature** à 300 caractères.
- `guid` différent du lien (`https://www.humanite.fr/?p=4001843`) : la clé anti-doublon est
  `(source, lien)`, pas le guid.
- Plusieurs `category` par item : la première va dans `rubrique`, toutes restent dans `payload`.
- Balises propres à WordPress (`surtitre`, `post-id`) : ignorées.
- Items promotionnels (« l'intégrale, réservée à nos abonnés ») : pas de l'actualité, à filtrer au TD 4.

### La Dépêche du Midi
- Des articles anciens restent dans le flux. Le 30/11 : 48 du 30/11, 49 du 29/11, 2 du 28/11,
  **1 du 17/09/2026 et 1 du 16/10/2025**. Filtre « moins de 24 h » sur `publie_le` obligatoire.
- `enclosure` (image) : **écartée**.

### Sud Ouest : protection anti-robots
Le 30/11, le flux répond par moments `302` vers lui-même, avec un cookie Imperva (`incap_ses_…`) et
une page HTML « Loading » au lieu du XML. C'est un contrôle anti-robots : **on ne le contourne pas**
(pas de faux navigateur, pas de réutilisation de cookie). Le collecteur verra une erreur de flux
illisible ; si elle se répète, la source passera en sommeil. Si le blocage dure, on la remplace par
une autre source PQR de la même région ou d'une autre (Midi Libre, L'Est Républicain).

### Le texte intégral
Aucun flux relevé ce jour ne contient `content:encoded`, mais le piège existe : 20 Minutes met
l'article entier dans une balise `body`. Le collecteur garde une liste blanche de champs et ignore
`content`, `content:encoded` et `body` quoi qu'il arrive (fixture `tests/fixtures/pieges.xml`).

### RSS 2.0 et Atom
Les deux formats ne nomment pas les champs pareil : `pubDate` / `updated`, `description` / `summary`
/ `content`, `guid` / `id`. Tous nos flux sont en RSS 2.0 aujourd'hui, mais le collecteur utilise
`feedparser`, qui unifie les deux formats, les dates et les encodages.

## Le Monde

Collecté. La balise `<copyright>` du flux réserve l'usage à un cadre « strictement personnel,
non professionnel et non collectif » ; nous l'utilisons dans le cadre pédagogique du module, à la
demande de l'enseignant. Précautions :
- on ne garde que le titre, l'extrait (300 caractères au plus), le lien et la date, jamais le texte intégral ;
- chaque item renvoie vers l'article sur lemonde.fr et cite la source ;
- les données collectées ne sont pas commitées (`articles_bruts/` est ignoré par Git) et l'édition
  n'est pas publiée en dehors du cours.

Particularités techniques : ni ETag ni Last-Modified (`max-age=0`), donc le flux est retéléchargé à
chaque passage ; 16 items couvrant environ 11 h ; `media:content` (image) écarté.

## Refaire les relevés

En-têtes de toutes les sources :

```bash
python3 -c "import csv; [print(r['nom'] + '|' + r['acces'].split()[0]) for r in csv.DictReader(open('sources.csv'))]" | while IFS='|' read nom url; do
  echo "== $nom"
  curl -s -A "LaGazetteBot (projet etudiant)" -D - -o /dev/null "$url" | grep -iE '^(HTTP|etag|last-modified|cache-control)'
done
```

Articles par jour dans un flux :

```bash
curl -s -A "LaGazetteBot (projet etudiant)" https://www.ladepeche.fr/rss.xml | grep -o '<pubDate>[^<]*' | cut -c15-25 | sort | uniq -c
```
