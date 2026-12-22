"""Date limite, saisies anormales, exports et clés (audit du 22/12/2026, sections 4 et 6)."""
import datetime
import io

import pytest
from openpyxl import load_workbook

import app as app_module
import archives
import auth
import dashboard
import horloge
import migrate
import saisie
import seed_demo
from db import get_connection

LIMITE = datetime.date(2026, 4, 24)  # compétition 1 de la démo


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATEFORME_DB", str(tmp_path / "t.db"))
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    migrate.migrate()
    conn = get_connection()
    seed_demo.seed(conn)
    auth.creer_utilisateur(conn, "admin@x.fr", "Admin", "pw-admin", "admin")
    conn.close()
    app_module.app.config["TESTING"] = True
    c = app_module.app.test_client()
    c.post("/login", data={"email": "admin@x.fr", "mdp": "pw-admin"})
    return c


def _le(monkeypatch, jour):
    monkeypatch.setattr(saisie, "aujourdhui", lambda: jour)


def _miens(client, token="tok-chalons"):
    d = client.get(f"/api/c/{token}").get_json()
    return d, [q["id"] for q in d["qualifies"] if q["mine"]]


def _envoyer(client, ids, token="tok-chalons", **extra):
    return client.post(f"/api/confirm/{token}", json={
        "participations": [{"qualifie_id": i, "present": False} for i in ids], **extra})


def test_page_close_apres_la_date_limite(client, monkeypatch):
    """Clément 2026-12-22 : lecture seule dès le lendemain de la date limite."""
    _le(monkeypatch, LIMITE)
    d, ids = _miens(client)
    assert d["close"] is False and _envoyer(client, ids).status_code == 201  # jour même : ouvert
    _le(monkeypatch, LIMITE + datetime.timedelta(days=1))
    d, ids = _miens(client)
    assert d["close"] is True and d["qualifies"]
    r = _envoyer(client, ids)
    assert r.status_code == 409 and "date limite" in r.get_json()["error"]
    # le secrétariat corrige encore, mais n'envoie plus de lien inutile
    assert client.post("/api/dashboard/corriger/1", json={"participations": [
        {"qualifie_id": ids[0], "present": False}]}).status_code == 200
    r = client.post("/api/dashboard/envoyer-lien/1")
    assert r.status_code == 409 and "Date limite" in r.get_json()["error"]
    # date limite repoussée : la page rouvre
    conn = get_connection()
    conn.execute("UPDATE competition SET date_limite='30/04/2026' WHERE id=1")
    conn.commit()
    conn.close()
    assert _envoyer(client, ids).status_code == 201


@pytest.mark.parametrize("texte", [None, "", "fin janvier", "dimanche 31 janvier"])
def test_date_limite_inconnue_jamais_close_mais_signalee(client, texte):
    assert saisie.limite_depassee(texte, datetime.date(2099, 1, 1)) is False
    conn = get_connection()
    conn.execute("UPDATE competition SET date_limite=? WHERE id=1", (texte,))
    conn.commit()
    conn.close()
    comps = {c["id"]: c for c in client.get("/api/dashboard").get_json()["competitions"]}
    assert comps[1]["date_limite_illisible"] is True and comps[2]["date_limite_illisible"] is False


@pytest.mark.parametrize("texte,attendu", [
    ("30 janvier au 1er février 2027", datetime.date(2027, 1, 30)),
    ("samedi 30 janvier et dimanche 1er février 2027", datetime.date(2027, 1, 30)),
    ("31 décembre au 2 janvier 2027", datetime.date(2026, 12, 31)),
    ("30/01 au 01/02/2027", datetime.date(2027, 1, 30)),
    ("30/01/2027 au 01/02/2027", datetime.date(2027, 1, 30)),
])
def test_plage_sur_deux_mois(texte, attendu):
    assert archives.parse_date(texte) == attendu


def test_page_ouverte_avant_une_modification(client):
    """La correction du secrétariat n'est plus écrasée par une vieille page, et inversement."""
    d, ids = _miens(client)
    tableau = next(k for c in client.get("/api/dashboard").get_json()["competitions"]
                   for k in c["clubs"] if k["token"] == "tok-chalons")
    r = _envoyer(client, ids, version=d["version"])
    assert r.status_code == 201
    corr = {"participations": [{"qualifie_id": ids[0], "present": False}]}
    r2 = client.post("/api/dashboard/corriger/1", json={**corr, "version": tableau["version"]})
    assert r2.status_code == 409  # le club a répondu entre-temps
    assert client.post("/api/dashboard/corriger/1", json={**corr, "version": r.get_json()["version"]}).status_code == 200
    r = _envoyer(client, ids, version=r.get_json()["version"])
    assert r.status_code == 409 and "Rechargez" in r.get_json()["error"]
    assert _envoyer(client, ids, version=_miens(client)[0]["version"]).status_code == 201


def _arb(**k):
    return {"nom": "A", "prenom": "B", "club": "C", "niveau": "national", **k}


def test_saisies_anormales_refusees(client):
    _, ids = _miens(client)
    url = "/api/confirm/tok-chalons"
    un = [{"qualifie_id": ids[0], "present": False}]
    for corps in ({"participations": un * 2}, {"participations": un, "arbitres": [_arb()] * 21},
                  {"participations": un, "arbitres": [_arb(nom=" ")]},
                  {"participations": un, "arbitres": [_arb(club=None)]},
                  {"participations": un, "arbitres": [_arb(nom="x" * 101)]},
                  {"participations": un, "arbitres": [_arb(nom=3)]},
                  {"participations": "x"}, {"participations": [1]}, {"participations": None},
                  {"participations": [{"qualifie_id": "1; DROP"}]},
                  {"participations": [{"qualifie_id": ids[0], "present": True, "taille_veste": 4}]}):
        for u in (url, "/api/dashboard/corriger/1"):
            r = client.post(u, json=corps)
            assert r.status_code == 400 and r.get_json()["error"], (u, corps)
    assert _miens(client)[0]["statut"] == "en_attente"


def test_exports_excel_texte_dangereux_ou_invisible(client):
    conn = get_connection()
    conn.execute("INSERT INTO arbitre(confirmation_id,nom,prenom,club,niveau) "
                 "VALUES (3,'=1+1',?, 'Metz','national')", ("Lé\x0ba",))
    conn.execute("UPDATE confirmation SET statut='confirmee' WHERE id=3")
    conn.execute("UPDATE club SET correspondant='=HYPERLINK(\"x\")' WHERE id=1")
    conn.execute("UPDATE competition SET archivee=1, date_archivage='2026-06-01T00:00:00' WHERE id=2")
    conn.commit()
    simple = dashboard.construire_xlsx("x", *dashboard.participations_export(conn, 2))
    saison = archives.export_saison(conn, "2025-2026", "a@x.fr")
    conn.close()
    for contenu, col in ((simple, "B"), (saison, "C")):
        ws = load_workbook(io.BytesIO(contenu))["Arbitres"]
        c = ws[f"{col}2"]
        assert (c.value, c.data_type) == ("=1+1", "s")
        assert ws.cell(2, c.column + 1).value == "Léa"
    ws = load_workbook(io.BytesIO(client.get("/api/clubs/export").data)).active
    assert not [c for l in ws for c in l if c.data_type == "f"]


def test_nettoyage_a_la_saisie(client):
    _, ids = _miens(client)
    r = _envoyer(client, ids, arbitres=[_arb(prenom="  Lé\x0ba \n")])
    assert r.get_json()["arbitres"][0]["prenom"] == "Lé a"


def test_cles_par_defaut_refusees_en_ligne(client, monkeypatch):
    en_ligne = {"base_url": "https://atrcrege.pythonanywhere.com"}
    assert client.get("/api/suivi/admin-local").status_code == 200
    assert client.get("/api/suivi/admin-local", **en_ligne).status_code == 404
    monkeypatch.setenv("ADMIN_TOKEN", "CHANGEME-token-secret")
    assert client.get("/api/suivi/CHANGEME-token-secret").status_code == 404
    monkeypatch.setenv("ADMIN_TOKEN", "vrai-jeton")
    assert client.get("/api/suivi/vrai-jeton", **en_ligne).status_code == 200
    assert client.get("/api/suivi/é", **en_ligne).status_code == 404
    for cle in ("", "CHANGEME-cle-session-secrete"):
        monkeypatch.setenv("SECRET_KEY", cle)
        a, b = app_module.create_app().secret_key, app_module.create_app().secret_key
        assert a != b and len(a) == 64
    monkeypatch.setenv("SECRET_KEY", "vraie-cle")
    assert app_module.create_app().secret_key == "vraie-cle"


def test_heure_de_paris():
    if horloge.PARIS is None:
        pytest.skip("fuseaux indisponibles")
    utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    assert round((horloge.maintenant() - utc).total_seconds() / 3600) in (1, 2)
