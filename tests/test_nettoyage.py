"""Nettoyage et rapport de qualité, de bout en bout : fichiers bruts → tables → rapport."""

from datetime import UTC, datetime, timedelta

from gazette.flux import identifiant
from gazette.nettoyage import nettoyer
from gazette.rapport import ecrire_rapport
from gazette.stockage import ecrire_items

MAINTENANT = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
SOURCES = ("Le Progrès", "Le Dauphiné", "La Croix")


def brut(source, titre, lien, heures=2, resume="Un résumé.", **autres):
    """Un item au format de articles_bruts/ (dates en texte ISO, comme sur disque)."""
    return {
        "id": identifiant(source, lien),
        "source": source,
        "lien": lien,
        "titre": titre,
        "resume": resume,
        "publie_le": (MAINTENANT - timedelta(hours=heures)).isoformat(),
        "recupere_le": (MAINTENANT - timedelta(minutes=30)).isoformat(),
        "rubrique": None,
        "payload": {},
        **autres,
    }


ITEMS = [
    brut("Le Progrès", "Rénovation : les 5 signaux d'alerte pour les propriétaires", "https://p/1"),
    brut(
        "Le Dauphiné", "Rénovation : les 5 signaux d'alerte pour les propriétaires", "https://d/1"
    ),
    brut("La Croix", "Vidéo. $content.TitleNoTags", "https://c/1"),
    brut("La Croix", "La Dépêche lance son espace jeux en ligne", "https://c/2", heures=24 * 400),
    brut("La Croix", "Le Sénat adopte la partie recettes du budget 2027", "https://c/3"),
]


def preparer(conn, tmp_path, items=ITEMS):
    for nom in SOURCES:
        conn.execute(
            "INSERT INTO sources (nom, type, url_flux) VALUES (%s, 'PQR', 'https://x')", (nom,)
        )
    ecrire_items(items, tmp_path / "bruts")
    return tmp_path / "bruts"


def test_chaque_item_va_dans_une_seule_table(conn, tmp_path):
    base = preparer(conn, tmp_path)

    compteurs = nettoyer(conn, base, maintenant=MAINTENANT)

    assert (compteurs["entres"], compteurs["gardes"], compteurs["rejetes"]) == (5, 2, 3)
    lignes = conn.execute("SELECT regle, count(*) AS n FROM rejets GROUP BY regle")
    regles = {r["regle"]: r["n"] for r in lignes}
    assert regles == {"R01_titre_vide": 1, "R04_trop_vieux": 1, "R13_doublon_exact": 1}
    total = conn.execute(
        "SELECT (SELECT count(*) FROM articles_propres) + (SELECT count(*) FROM rejets) AS n"
    ).fetchone()["n"]
    assert total == 5


def test_relancer_ne_traite_rien_deux_fois(conn, tmp_path):
    base = preparer(conn, tmp_path)

    nettoyer(conn, base, maintenant=MAINTENANT)
    second = nettoyer(conn, base, maintenant=MAINTENANT)

    assert (second["entres"], second["gardes"], second["rejetes"]) == (0, 0, 0)


def test_doublon_avec_un_article_garde_lors_d_un_passage_precedent(conn, tmp_path):
    base = preparer(conn, tmp_path, ITEMS[:1])
    nettoyer(conn, base, maintenant=MAINTENANT)

    ecrire_items([ITEMS[1]], base)  # la reprise arrive au passage suivant
    second = nettoyer(conn, base, maintenant=MAINTENANT)

    assert second["par_regle"] == {"R13_doublon_exact": 1}


def test_tracabilite_de_l_article_propre_au_fichier_brut(conn, tmp_path):
    base = preparer(conn, tmp_path)
    nettoyer(conn, base, maintenant=MAINTENANT)

    ligne = conn.execute(
        "SELECT a.id, a.fichier_brut, s.nom FROM articles_propres a"
        " JOIN sources s ON s.nom = a.source WHERE a.lien = 'https://c/3'"
    ).fetchone()

    assert (base / ligne["fichier_brut"]).exists()
    assert ligne["fichier_brut"].endswith(f"{ligne['id']}.json")
    assert ligne["nom"] == "La Croix"


def test_article_propre_normalise(conn, tmp_path):
    base = preparer(
        conn,
        tmp_path,
        [brut("La Croix", "<b>Élections</b> : le débat s’anime", "https://c/9", resume="x " * 400)],
    )
    nettoyer(conn, base, maintenant=MAINTENANT)

    ligne = conn.execute("SELECT titre, resume, publie_le FROM articles_propres").fetchone()
    assert ligne["titre"] == "Élections : le débat s’anime"
    assert len(ligne["resume"]) <= 300
    assert ligne["publie_le"] == MAINTENANT - timedelta(hours=2)


def test_fichier_illisible_compte_et_n_arrete_pas(conn, tmp_path):
    base = preparer(conn, tmp_path)
    (base / "la-croix" / "casse.json").write_text("{pas du json", encoding="utf-8")

    compteurs = nettoyer(conn, base, maintenant=MAINTENANT)

    assert (compteurs["illisibles"], compteurs["entres"]) == (1, 5)


def test_rapport_du_jour(conn, tmp_path):
    base = preparer(conn, tmp_path)
    compteurs = nettoyer(conn, base, maintenant=MAINTENANT)

    chemin, stats = ecrire_rapport(
        conn, tmp_path / "rapports", jour=MAINTENANT.date(), dernier_passage=compteurs
    )

    texte = chemin.read_text(encoding="utf-8")
    assert chemin.name == "qualite-2026-11-30.md"
    assert (stats["entres"], stats["gardes"], stats["rejetes"]) == (5, 2, 3)
    assert "| 5 | 2 | 3 | 60% |" in texte  # en bref
    for titre in ("cinq rejets les plus fréquents", "Rejets par règle", "Par source"):
        assert titre in texte
    assert "`R13_doublon_exact`" in texte
    la_croix = next(s for s in stats["par_source"] if s["source"] == "La Croix")
    assert (la_croix["entres"], la_croix["rejetes"]) == (3, 2)
    assert "| La Croix | 3 | 1 | 2 | 67% |" in texte  # sous le seuil de 80 % : pas de ⚠️


def test_rapport_signale_une_source_presque_toute_rejetee(conn, tmp_path):
    items = [brut("La Croix", f"Vidéo. $content.{i}", f"https://c/{i}") for i in range(5)]
    base = preparer(conn, tmp_path, items)
    nettoyer(conn, base, maintenant=MAINTENANT)

    chemin, _ = ecrire_rapport(conn, tmp_path / "rapports", jour=MAINTENANT.date())

    assert "| La Croix | 5 | 0 | 5 | 100% ⚠️ |" in chemin.read_text(encoding="utf-8")
