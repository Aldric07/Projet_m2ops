"""Collecteur multi-sources, de bout en bout : vrai PostgreSQL, faux serveur de flux local."""

from pathlib import Path

from gazette.collecteur import collecter_tout

FIXTURES = Path(__file__).parent / "fixtures"
FLUX = (FIXTURES / "lacroix_site.xml").read_bytes()


def flux_ok(_entetes):
    return 200, {"Content-Type": "application/rss+xml"}, FLUX


def source(conn, nom: str) -> dict:
    return conn.execute("SELECT * FROM sources WHERE nom = %s", (nom,)).fetchone()


def collectes(conn, nom: str) -> list[dict]:
    return conn.execute("SELECT * FROM collectes WHERE source = %s ORDER BY id", (nom,)).fetchall()


def test_une_source_qui_marche(conn, serveur, ajouter_source, tmp_path):
    serveur.routes["/rss"] = flux_ok
    ajouter_source("La Croix", f"{serveur.url}/rss")

    compteurs = collecter_tout(conn, tmp_path)

    assert (compteurs["sources"], compteurs["ok"], compteurs["ecrits"]) == (1, 1, 3)
    assert len(list(tmp_path.rglob("*.json"))) == 3
    assert source(conn, "La Croix")["derniere_reussite"] is not None
    (passage,) = collectes(conn, "La Croix")
    assert (passage["statut"], passage["http"], passage["recus"], passage["ecrits"]) == (
        "ok",
        200,
        3,
        3,
    )


def test_etag_et_304(conn, serveur, ajouter_source, tmp_path):
    def avec_etag(entetes):
        if entetes.get("If-None-Match") == '"v1"':
            return 304, {"ETag": '"v1"'}, b""
        return 200, {"ETag": '"v1"', "Last-Modified": "Mon, 30 Nov 2026 05:00:00 GMT"}, FLUX

    serveur.routes["/rss"] = avec_etag
    ajouter_source("La Croix", f"{serveur.url}/rss")

    collecter_tout(conn, tmp_path)
    second = collecter_tout(conn, tmp_path)

    assert (second["non_modifie"], second["recus"]) == (1, 0)
    _, entetes = serveur.requetes[-1]
    assert entetes["If-None-Match"] == '"v1"'
    assert entetes["If-Modified-Since"] == "Mon, 30 Nov 2026 05:00:00 GMT"
    assert source(conn, "La Croix")["etag"] == '"v1"'
    assert [p["statut"] for p in collectes(conn, "La Croix")] == ["ok", "non_modifie"]


def test_user_agent_qui_dit_qui_on_est(conn, serveur, ajouter_source, tmp_path):
    serveur.routes["/rss"] = flux_ok
    ajouter_source("La Croix", f"{serveur.url}/rss")

    collecter_tout(conn, tmp_path)

    _, entetes = serveur.requetes[0]
    assert entetes["User-Agent"].startswith("LaGazetteBot/")
    assert "If-None-Match" not in entetes  # aucun ETag connu au premier passage


def test_404_compte_un_echec(conn, serveur, ajouter_source, tmp_path):
    serveur.routes["/disparu"] = lambda _e: (404, {}, b"Not Found")
    ajouter_source("Disparu", f"{serveur.url}/disparu")

    compteurs = collecter_tout(conn, tmp_path)

    etat = source(conn, "Disparu")
    assert compteurs["echec"] == 1
    assert etat["echecs_consecutifs"] == 1
    assert etat["derniere_erreur"] == "ErreurPermanente: HTTP 404"
    (passage,) = collectes(conn, "Disparu")
    assert (passage["statut"], passage["http"]) == ("echec", 404)


def test_flux_casse_compte_un_echec(conn, serveur, ajouter_source, tmp_path):
    page = b"<HTML><HEAD><TITLE>Loading</TITLE></HEAD><BODY>Loading</BODY></HTML>"
    serveur.routes["/casse"] = lambda _e: (200, {"Content-Type": "text/html"}, page)
    ajouter_source("Cassé", f"{serveur.url}/casse")

    compteurs = collecter_tout(conn, tmp_path)

    assert compteurs["echec"] == 1
    assert source(conn, "Cassé")["derniere_erreur"].startswith("FluxIllisible")


def test_une_source_en_panne_n_arrete_pas_les_autres(conn, serveur, ajouter_source, tmp_path):
    serveur.routes["/panne"] = lambda _e: (404, {}, b"")
    serveur.routes["/rss"] = flux_ok
    ajouter_source("A en panne", f"{serveur.url}/panne")
    ajouter_source("B qui marche", f"{serveur.url}/rss")

    compteurs = collecter_tout(conn, tmp_path)

    assert (compteurs["sources"], compteurs["echec"], compteurs["ok"]) == (2, 1, 1)
    assert compteurs["ecrits"] == 3


def test_une_reussite_remet_le_compteur_a_zero(conn, serveur, ajouter_source, tmp_path):
    reponses = [lambda _e: (404, {}, b""), flux_ok]
    serveur.routes["/instable"] = lambda e: reponses[0](e)
    ajouter_source("Instable", f"{serveur.url}/instable")

    collecter_tout(conn, tmp_path)
    assert source(conn, "Instable")["echecs_consecutifs"] == 1
    reponses.pop(0)
    collecter_tout(conn, tmp_path)

    etat = source(conn, "Instable")
    assert (etat["echecs_consecutifs"], etat["derniere_erreur"]) == (0, None)


def test_option_source(conn, serveur, ajouter_source, tmp_path):
    serveur.routes["/a"] = flux_ok
    serveur.routes["/b"] = flux_ok
    ajouter_source("A", f"{serveur.url}/a")
    ajouter_source("B", f"{serveur.url}/b")

    compteurs = collecter_tout(conn, tmp_path, ["B"])

    assert compteurs["sources"] == 1
    assert (serveur.nb_requetes("/a"), serveur.nb_requetes("/b")) == (0, 1)


def test_source_inactive_pas_contactee(conn, serveur, ajouter_source, tmp_path):
    serveur.routes["/rss"] = flux_ok
    ajouter_source("Endormie", f"{serveur.url}/rss")
    conn.execute("UPDATE sources SET actif = FALSE WHERE nom = 'Endormie'")

    compteurs = collecter_tout(conn, tmp_path)

    assert compteurs["sources"] == 0
    assert serveur.nb_requetes("/rss") == 0
