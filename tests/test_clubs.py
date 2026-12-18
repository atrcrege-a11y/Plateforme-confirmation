"""Tests annuaire des clubs : page, export/import Excel et CSV, envoi aux 2 adresses."""
import datetime
import io
import os
import tempfile

import pytest
from openpyxl import Workbook, load_workbook

import migrate
import seed_demo
import auth
import clubs
import mailer
import rappels
from db import get_connection
import app as app_module


@pytest.fixture()
def env():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["PLATEFORME_DB"] = path
    migrate.migrate(path)
    conn = get_connection(path)
    seed_demo.seed(conn)
    auth.creer_utilisateur(conn, "sec@x.fr", "Sec", "pw-sec", "secretariat")
    conn.close()
    app_module.app.config["TESTING"] = True
    yield path
    os.environ.pop("PLATEFORME_DB", None)
    os.remove(path)


def _client():
    c = app_module.app.test_client()
    c.post("/login", data={"email": "sec@x.fr", "mdp": "pw-sec"})
    return c


def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _importer(c, contenu, nom, mode="apercu"):
    return c.post("/api/clubs/import", data={"mode": mode, "fichier": (io.BytesIO(contenu), nom)},
                  content_type="multipart/form-data")


def test_acces_protege(env):
    assert app_module.app.test_client().get("/api/clubs").status_code == 401


def test_export_puis_import_identique(env):
    c = _client()
    r = c.get("/api/clubs/export")
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.data)).active
    assert [x.value for x in ws[1]][:4] == ["Club", "Correspondant", "Mail", "Mail secondaire"]
    d = _importer(c, r.data, "clubs.xlsx").get_json()
    assert d["ajouts"] == [] and d["modifications"] == [] and d["identiques"] == 2


def test_apercu_ne_modifie_rien_puis_appliquer(env):
    c = _client()
    fichier = _xlsx([
        ["Club", "Correspondant", "Mail", "Mail secondaire"],
        ["C.E. de Chalons en Champagne", "Jean Dupont", "contact@chalons.fr", "jean@chalons.fr"],
        ["Nouveau Club Metz", "", "metz@club.fr", ""],
        ["Club sans mail", "X", "", ""],
        ["Club mal saisi", "", "pas-un-mail", ""],
    ])
    d = _importer(c, fichier, "clubs.xlsx").get_json()
    assert d["applique"] is False
    assert [a["club"] for a in d["ajouts"]] == ["Nouveau Club Metz"]
    m = d["modifications"][0]          # rapprochement sans accent
    assert m["club"] == "C.E. de Châlons en Champagne"
    assert m["changements"]["email"] == {"avant": "chalons@x.fr", "apres": "contact@chalons.fr"}
    assert len(d["erreurs"]) == 2 and d["absents"] == ["CE. Romarimontain"]
    assert len(c.get("/api/clubs").get_json()["clubs"]) == 2   # rien d'écrit

    d = _importer(c, fichier, "clubs.xlsx", "appliquer").get_json()
    assert d["applique"] is True
    liste = {x["nom"]: x for x in c.get("/api/clubs").get_json()["clubs"]}
    assert len(liste) == 3                                      # Romarimontain conservé
    ch = liste["C.E. de Châlons en Champagne"]
    assert (ch["correspondant"], ch["email"], ch["email2"]) == ("Jean Dupont", "contact@chalons.fr", "jean@chalons.fr")


def test_import_csv_point_virgule_cp1252(env):
    c = _client()
    contenu = "Club;Correspondant;Mail\nCE. Romarimontain;Hélène;rom@club.fr\n".encode("cp1252")
    d = _importer(c, contenu, "clubs.csv").get_json()
    assert d["modifications"][0]["changements"]["correspondant"]["apres"] == "Hélène"


def test_import_sans_entetes_refuse(env):
    r = _importer(_client(), _xlsx([["a", "b"], ["c", "d"]]), "x.xlsx")
    assert r.status_code == 400 and "Club" in r.get_json()["error"]


def test_modifier_fiche_et_validation(env):
    c = _client()
    r = c.put("/api/clubs/1", json={"correspondant": "Paul", "email": "faux", "email2": ""})
    assert r.status_code == 400 and "mail invalide" in r.get_json()["error"]
    r = c.put("/api/clubs/1", json={"correspondant": "Paul", "email": "a@b.fr", "email2": "c@d.fr"})
    assert r.status_code == 200
    ch = next(x for x in c.get("/api/clubs").get_json()["clubs"] if x["id"] == 1)
    assert ch["email2"] == "c@d.fr" and ch["a_renseigner"] is False


def test_adresse_provisoire_signalee_et_conservee(env):
    conn = get_connection(env)
    conn.execute("UPDATE club SET email=? WHERE id=2", (clubs.placeholder(),))
    conn.commit(); conn.close()
    c = _client()
    rom = next(x for x in c.get("/api/clubs").get_json()["clubs"] if x["id"] == 2)
    assert rom["a_renseigner"] is True
    assert c.put("/api/clubs/2", json={"correspondant": "Lucie"}).status_code == 200


def test_mails_club_aux_deux_adresses(env):
    assert mailer._adresses(["a@b.fr", "", "A@b.fr", "c@d.fr"]) == ["a@b.fr", "c@d.fr"]
    r = mailer.notifier_accuse_club("CDF", "CE X", clubs.destinataires("a@b.fr", "c@d.fr"), [], [])
    assert r["recipients"] == ["a@b.fr", "c@d.fr"]
    conn = get_connection(env)
    conn.execute("UPDATE club SET email2='second@x.fr' WHERE id=1")
    conn.commit()
    lim = conn.execute("SELECT date_limite FROM competition WHERE id=1").fetchone()[0]
    jour = rappels._parse_date(lim) - datetime.timedelta(days=3)
    cibles = [x for x in rappels.clubs_a_relancer(conn, jour) if x["token"] == "tok-chalons"]
    conn.close()
    assert cibles and cibles[0]["club_email"] == ["chalons@x.fr", "second@x.fr"]


def test_ajouter_et_supprimer_club(env):
    c = _client()
    r = c.post("/api/clubs", json={"nom": "Club Neuf", "email": "neuf@club.fr"})
    assert r.status_code == 201
    cid = r.get_json()["id"]
    assert c.post("/api/clubs", json={"nom": "CLUB NEUF", "email": "x@y.fr"}).status_code == 400  # doublon
    assert c.post("/api/clubs", json={"nom": "Autre", "email": "faux"}).status_code == 400
    assert c.delete(f"/api/clubs/{cid}").status_code == 200
    assert all(x["id"] != cid for x in c.get("/api/clubs").get_json()["clubs"])


def test_suppression_refusee_si_historique(env):
    c = _client()
    r = c.delete("/api/clubs/1")                      # Châlons a des tireurs en cours
    assert r.status_code == 409 and "en cours" in r.get_json()["error"]
    conn = get_connection(env)
    conn.execute("UPDATE competition SET archivee=1")
    conn.commit(); conn.close()
    r = c.delete("/api/clubs/1")
    assert r.status_code == 409 and "archivée" in r.get_json()["error"]


def test_armes_remplies_a_l_import_et_modifiables(env):
    import import_selecge
    conn = get_connection(env)
    for arme, nom in (("E", "Comp épée"), ("Sabre laser", "Comp laser")):
        import_selecge.importer(conn, {
            "competition": {"nom": nom, "categorie": "M15", "format": "individuel", "arme": arme,
                            "date": "2027-03-01"},
            "qualifies": [{"nom": "X", "prenom": "Y", "club": "CE. Romarimontain"}]})
    conn.commit(); conn.close()
    c = _client()
    rom = next(x for x in c.get("/api/clubs").get_json()["clubs"] if x["id"] == 2)
    assert "epee" in rom["armes"] and "sabre_laser" in rom["armes"]
    assert c.put("/api/clubs/2/armes", json={"armes": ["fleuret", "inconnue"]}).status_code == 200
    rom = next(x for x in c.get("/api/clubs").get_json()["clubs"] if x["id"] == 2)
    assert rom["armes"] == ["fleuret"]
    # export → colonne Armes ; import avec Armes modifiées
    ws = load_workbook(io.BytesIO(c.get("/api/clubs/export").data)).active
    assert ws["E1"].value == "Armes"
    assert next(r[4] for r in ws.iter_rows(values_only=True) if r[0] == "CE. Romarimontain") == "Fleuret"
    fichier = _xlsx([["Club", "Mail", "Armes"], ["CE. Romarimontain", "romari@x.fr", "Épée, Sabre laser"]])
    d = _importer(c, fichier, "c.xlsx", "appliquer").get_json()
    assert d["modifications"][0]["club"] == "CE. Romarimontain"
    rom = next(x for x in c.get("/api/clubs").get_json()["clubs"] if x["id"] == 2)
    assert rom["armes"] == ["epee", "sabre_laser"]


def test_migration_v9_reprend_les_armes(env):
    conn = get_connection(env)
    conn.execute("DELETE FROM club_arme")
    conn.execute("PRAGMA user_version = 8"); conn.commit(); conn.close()
    assert migrate.migrate(env) == migrate.SCHEMA_VERSION
    conn = get_connection(env)
    n = conn.execute("SELECT COUNT(*) FROM club_arme").fetchone()[0]
    conn.close()
    assert n > 0
