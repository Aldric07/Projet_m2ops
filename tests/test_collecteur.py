"""Collecteur multi-sources, de bout en bout : vrai PostgreSQL, faux serveur de flux local."""

from pathlib import Path

from gazette import db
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


# --- Reprise et mise en sommeil (étape 5) ------------------------------------------------

SANS_ATTENTE = {"tentatives": 3, "delai": 0, "dormir": lambda _s: None}


def en_panne(_entetes):
    return 503, {}, b"Service Unavailable"


def test_source_en_panne_503_reessayee_puis_mise_en_sommeil(
    conn, serveur, ajouter_source, tmp_path
):
    """Test obligatoire du TD : une source qui renvoie toujours 503."""
    serveur.routes["/panne"] = en_panne
    ajouter_source("En panne", f"{serveur.url}/panne")

    for passage in range(1, 4):
        compteurs = collecter_tout(conn, tmp_path, **SANS_ATTENTE)
        assert source(conn, "En panne")["echecs_consecutifs"] == passage
        assert serveur.nb_requetes("/panne") == 3 * passage  # 3 tentatives par passage

    etat = source(conn, "En panne")
    assert compteurs["mises_en_sommeil"] == ["En panne"]
    assert compteurs["sommeil"] == 1
    assert etat["actif"] is False
    assert etat["en_sommeil_depuis"] is not None
    assert etat["derniere_erreur"].endswith("HTTP 503")

    # Endormie : le passage suivant ne la contacte plus.
    collecter_tout(conn, tmp_path, **SANS_ATTENTE)
    assert serveur.nb_requetes("/panne") == 9

    assert [p["statut"] for p in collectes(conn, "En panne")] == ["echec", "echec", "sommeil"]


def test_deux_passages_zero_doublon(conn, serveur, ajouter_source, tmp_path):
    """Test obligatoire du TD : sans ETag, le flux est relu en entier, mais rien n'est réécrit."""
    serveur.routes["/rss"] = flux_ok  # ni ETag ni Last-Modified
    ajouter_source("La Croix", f"{serveur.url}/rss")

    premier = collecter_tout(conn, tmp_path, **SANS_ATTENTE)
    second = collecter_tout(conn, tmp_path, **SANS_ATTENTE)

    assert (premier["recus"], premier["ecrits"], premier["ignores"]) == (3, 3, 0)
    assert (second["recus"], second["ecrits"], second["ignores"]) == (3, 0, 3)
    assert len(list(tmp_path.rglob("*.json"))) == 3
    assert serveur.nb_requetes("/rss") == 2  # le flux a bien été relu deux fois


def test_503_puis_200_la_reprise_reussit(conn, serveur, ajouter_source, tmp_path):
    reponses = [en_panne, flux_ok]
    serveur.routes["/instable"] = lambda e: reponses.pop(0)(e)
    ajouter_source("Instable", f"{serveur.url}/instable")

    compteurs = collecter_tout(conn, tmp_path, **SANS_ATTENTE)

    assert (compteurs["ok"], compteurs["ecrits"]) == (1, 3)
    assert source(conn, "Instable")["echecs_consecutifs"] == 0
    assert serveur.nb_requetes("/instable") == 2


def test_retry_after_transmis_a_l_attente(conn, serveur, ajouter_source, tmp_path):
    reponses = [lambda _e: (429, {"Retry-After": "5"}, b""), flux_ok]
    serveur.routes["/limite"] = lambda e: reponses.pop(0)(e)
    ajouter_source("Limitée", f"{serveur.url}/limite")
    attentes = []

    collecter_tout(conn, tmp_path, tentatives=3, delai=2.0, dormir=attentes.append)

    assert attentes == [5.0]


def test_404_une_seule_requete(conn, serveur, ajouter_source, tmp_path):
    serveur.routes["/disparu"] = lambda _e: (404, {}, b"")
    ajouter_source("Disparu", f"{serveur.url}/disparu")
    attentes = []

    collecter_tout(conn, tmp_path, tentatives=3, delai=2.0, dormir=attentes.append)

    assert (serveur.nb_requetes("/disparu"), attentes) == (1, [])


def test_source_reveillee_de_nouveau_collectee(conn, serveur, ajouter_source, tmp_path):
    serveur.routes["/rss"] = en_panne
    ajouter_source("Dormeuse", f"{serveur.url}/rss")
    for _ in range(3):
        collecter_tout(conn, tmp_path, **SANS_ATTENTE)
    assert source(conn, "Dormeuse")["actif"] is False

    serveur.routes["/rss"] = flux_ok
    db.reactiver_source(conn, "Dormeuse")
    compteurs = collecter_tout(conn, tmp_path, **SANS_ATTENTE)

    assert (compteurs["ok"], compteurs["ecrits"]) == (1, 3)


# --- Coupure réseau de la machine (incident du 01/12) ----------------------------------------

HORS_LIGNE = {**SANS_ATTENTE, "sonde": lambda _hotes: False}


def test_sans_reseau_aucune_source_n_est_contactee_ni_penalisee(
    conn, serveur, ajouter_source, tmp_path
):
    serveur.routes["/rss"] = flux_ok
    ajouter_source("A", f"{serveur.url}/rss")
    ajouter_source("B", f"{serveur.url}/rss")

    for _ in range(5):  # bien plus que le seuil de mise en sommeil
        compteurs = collecter_tout(conn, tmp_path, **HORS_LIGNE)

    assert compteurs["hors_ligne"] is True
    assert compteurs["non_collectees"] == ["A", "B"]
    assert (compteurs["sources"], compteurs["mises_en_sommeil"]) == (0, [])
    assert serveur.nb_requetes("/rss") == 0
    for nom in ("A", "B"):
        etat = source(conn, nom)
        assert (etat["actif"], etat["echecs_consecutifs"]) == (True, 0)
        assert collectes(conn, nom) == []


def test_coupure_en_plein_passage_arrete_sans_compter_d_echec(
    conn, serveur, ajouter_source, tmp_path
):
    """Le réseau tombe après la 1re source : la 2e échoue en connexion, la sonde dit « coupé »."""
    serveur.routes["/rss"] = flux_ok
    ajouter_source("A", f"{serveur.url}/rss")
    ajouter_source("B", "http://127.0.0.1:9/rss")  # port fermé : erreur de connexion
    ajouter_source("C", f"{serveur.url}/rss")
    reponses = iter([True, False])  # avant le passage : réseau ; après l'erreur de B : coupé

    compteurs = collecter_tout(conn, tmp_path, sonde=lambda _h: next(reponses), **SANS_ATTENTE)

    assert compteurs["hors_ligne"] is True
    assert (compteurs["ok"], compteurs["non_collectees"]) == (1, ["B", "C"])
    assert source(conn, "B")["echecs_consecutifs"] == 0
    assert collectes(conn, "B") == [] and collectes(conn, "C") == []


def test_avec_reseau_une_source_injoignable_compte_bien_un_echec(
    conn, serveur, ajouter_source, tmp_path
):
    """Les autres sources répondent : c'est cette source-là qui a un problème."""
    serveur.routes["/rss"] = flux_ok
    ajouter_source("A", f"{serveur.url}/rss")
    ajouter_source("B", "http://127.0.0.1:9/rss")

    compteurs = collecter_tout(conn, tmp_path, sonde=lambda _h: True, **SANS_ATTENTE)

    assert (compteurs["hors_ligne"], compteurs["ok"], compteurs["echec"]) == (False, 1, 1)
    assert source(conn, "B")["echecs_consecutifs"] == 1


def test_resolution_dns():
    from gazette.collecteur import resolution_dns

    assert resolution_dns(["localhost"]) is True
    assert resolution_dns(["nexiste-pas.invalid"]) is False  # .invalid : jamais résolu (RFC 2606)
    assert resolution_dns(["nexiste-pas.invalid", "localhost"]) is True
    assert resolution_dns([]) is True
