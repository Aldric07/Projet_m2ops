"""La commande `gazette`, appelée comme depuis un terminal (vrai PostgreSQL, faux serveur)."""

from gazette import db
from gazette.cli import main


def lancer(url_bdd, tmp_path, *arguments) -> int:
    return main(["--database-url", url_bdd, "--articles-bruts", str(tmp_path), *arguments])


def test_sans_database_url_code_2(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert main(["--database-url", "", "migrate"]) == 2
    assert "DATABASE_URL manquant" in capsys.readouterr().err


def test_collecter_finit_en_erreur_quand_une_source_s_endort(
    conn, url_bdd, serveur, ajouter_source, tmp_path, capsys
):
    serveur.routes["/disparu"] = lambda _e: (404, {}, b"")  # erreur définitive : pas d'attente
    ajouter_source("Disparu", f"{serveur.url}/disparu")

    codes = [lancer(url_bdd, tmp_path, "collecter") for _ in range(3)]

    assert codes == [0, 0, 1]  # 1 au passage qui la met en sommeil
    assert "mise(s) en sommeil : Disparu" in capsys.readouterr().err
    assert lancer(url_bdd, tmp_path, "collecter") == 0  # endormie : plus contactée, plus d'erreur


def test_reactiver(conn, url_bdd, ajouter_source, tmp_path, capsys):
    ajouter_source("Dormeuse", "http://127.0.0.1:9/rss")
    for _ in range(3):
        db.enregistrer_echec(conn, "Dormeuse", db_maintenant(conn), "ErreurPermanente: HTTP 404")

    assert lancer(url_bdd, tmp_path, "sources", "reactiver", "Dormeuse") == 0
    assert '"reactivee": "Dormeuse"' in capsys.readouterr().out
    assert db.sources_actives(conn)[0]["nom"] == "Dormeuse"


def test_reactiver_source_inconnue(conn, url_bdd, tmp_path, capsys):
    assert lancer(url_bdd, tmp_path, "sources", "reactiver", "Inconnue") == 1
    assert "source inconnue : Inconnue" in capsys.readouterr().err


def test_etat_affiche_le_sommeil(conn, url_bdd, ajouter_source, tmp_path, capsys):
    ajouter_source("Dormeuse", "http://127.0.0.1:9/rss")
    ajouter_source("Éveillée", "http://127.0.0.1:9/rss")
    for _ in range(3):
        db.enregistrer_echec(conn, "Dormeuse", db_maintenant(conn), "ErreurTransitoire: HTTP 503")

    assert lancer(url_bdd, tmp_path, "sources", "etat") == 0
    sortie = capsys.readouterr().out
    ligne_dormeuse = next(ligne for ligne in sortie.splitlines() if ligne.startswith("Dormeuse"))
    assert " sommeil " in ligne_dormeuse
    assert "en sommeil depuis" in sortie
    assert "ErreurTransitoire: HTTP 503" in sortie
    ligne_eveillee = next(ligne for ligne in sortie.splitlines() if ligne.startswith("Éveillée"))
    assert " actif " in ligne_eveillee


def db_maintenant(conn):
    return conn.execute("SELECT now() AS t").fetchone()["t"]


def test_dates_affichees_en_heure_de_paris():
    from datetime import UTC, datetime

    from gazette.cli import _date

    assert _date(datetime(2026, 11, 30, 15, 14, tzinfo=UTC)) == "2026-11-30 16:14"  # hiver : +1 h
    assert _date(datetime(2026, 7, 14, 10, 0, tzinfo=UTC)) == "2026-07-14 12:00"  # été : +2 h
    assert _date(None) == "jamais"


def test_collecter_sans_reseau_finit_en_erreur_sans_endormir(
    conn, url_bdd, ajouter_source, tmp_path, capsys
):
    ajouter_source("Injoignable", "http://nexiste-pas.invalid/rss")  # seul hôte : ne se résout pas

    codes = [lancer(url_bdd, tmp_path, "collecter") for _ in range(4)]

    assert codes == [1, 1, 1, 1]
    assert "pas de réseau" in capsys.readouterr().err
    etat = conn.execute("SELECT actif, echecs_consecutifs FROM sources").fetchone()
    assert (etat["actif"], etat["echecs_consecutifs"]) == (True, 0)
