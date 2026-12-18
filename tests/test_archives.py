"""Tests archivage / purge par saison."""
import datetime
import io
import os
import tempfile

import pytest
from openpyxl import load_workbook

import migrate
import seed_demo
import auth
import archives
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
    auth.creer_utilisateur(conn, "admin@x.fr", "Admin", "pw-admin", "admin")
    auth.creer_utilisateur(conn, "sec@x.fr", "Sec", "pw-sec", "secretariat")
    conn.close()
    app_module.app.config["TESTING"] = True
    yield path
    os.environ.pop("PLATEFORME_DB", None)
    os.remove(path)


def _client(email, mdp):
    c = app_module.app.test_client()
    c.post("/login", data={"email": email, "mdp": mdp})
    return c


def test_saison_de():
    assert archives.saison_de("2026-06-14") == "2025-2026"
    assert archives.saison_de("2026-09-01") == "2026-2027"
    assert archives.saison_de(None, "2026-10-03") == "2026-2027"
    assert archives.saison_de("", "") == archives.SANS_DATE


def test_migration_v5_vers_v6(tmp_path):
    db = str(tmp_path / "v5.db")
    conn = get_connection(db)
    with open(os.path.join(migrate.BASE_DIR, "schema.sql"), encoding="utf-8") as f:
        sql = f.read()
    # simule une base v5 : schéma sans les colonnes/tables v6
    sql = sql.replace(",\n    rappel          TEXT                           -- v8 : rappel quotas et critères (texte libre)", "")
    sql = sql.replace(",\n    -- archivage (v6) : masquée du dashboard, lien club en lecture seule\n"
                      "    archivee        INTEGER NOT NULL DEFAULT 0,    -- bool 0/1\n"
                      "    date_archivage  TEXT", "")
    sql = sql.replace(",\n    correspondant TEXT,\n    email2    TEXT", "")  # colonnes v7
    sql = sql.split("-- Suivi export / purge")[0] + "-- Qualifiés" + sql.split("-- Qualifiés", 1)[1]
    conn.executescript(sql)
    conn.execute("PRAGMA user_version = 5")
    conn.commit()
    conn.close()
    assert migrate.migrate(db) == migrate.SCHEMA_VERSION
    conn = get_connection(db)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(competition)")]
    assert "archivee" in cols and "date_archivage" in cols
    conn.execute("SELECT * FROM archive_saison").fetchall()
    cols = [r[1] for r in conn.execute("PRAGMA table_info(club)")]
    assert "correspondant" in cols and "email2" in cols  # v7
    assert "rappel" in [r[1] for r in conn.execute("PRAGMA table_info(competition)")]  # v8
    conn.close()


def test_archiver_masque_du_dashboard_et_restaurer(env):
    c = _client("sec@x.fr", "pw-sec")
    assert c.post("/api/dashboard/archiver/1").status_code == 200
    actives = [x["id"] for x in c.get("/api/dashboard").get_json()["competitions"]]
    arch = c.get("/api/dashboard?archivees=1").get_json()["competitions"]
    assert 1 not in actives and [x["id"] for x in arch] == [1]
    assert arch[0]["saison"] == "2025-2026" and arch[0]["archivee"] is True
    assert c.post("/api/dashboard/archiver/1").status_code == 404  # déjà archivée
    assert c.post("/api/dashboard/restaurer/1").status_code == 200
    assert 1 in [x["id"] for x in c.get("/api/dashboard").get_json()["competitions"]]


def test_archiver_terminees(env):
    conn = get_connection(env)
    conn.execute("UPDATE competition SET date='2099-01-01' WHERE id=2")
    conn.commit()
    ids = archives.archiver_terminees(conn, today=datetime.date(2026, 12, 18))
    assert 1 in ids and 2 not in ids
    conn.close()


def test_lien_club_lecture_seule_si_archivee(env):
    conn = get_connection(env)
    archives.archiver(conn, 1)
    conn.close()
    c = app_module.app.test_client()
    assert c.get("/api/c/tok-chalons").get_json()["archivee"] is True
    r = c.post("/api/confirm/tok-chalons", json={"participations": [], "arbitres": []})
    assert r.status_code == 409


def test_correction_refusee_si_archivee(env):
    conn = get_connection(env)
    archives.archiver(conn, 1)
    conn.close()
    r = _client("admin@x.fr", "pw-admin").post("/api/dashboard/corriger/1", json={})
    assert r.status_code == 409


def test_pas_de_rappel_si_archivee(env):
    conn = get_connection(env)
    limite = datetime.date.fromisoformat(
        conn.execute("SELECT date_limite FROM competition WHERE id=1").fetchone()[0])
    jour = limite - datetime.timedelta(days=rappels.JOURS_RAPPEL[0])
    avant = [r for r in rappels.clubs_a_relancer(conn, jour) if r["competition_nom"].startswith("Fête")]
    archives.archiver(conn, 1)
    apres = [r for r in rappels.clubs_a_relancer(conn, jour) if r["competition_nom"].startswith("Fête")]
    assert avant and not apres
    conn.close()


def test_purge_exige_export_admin_et_confirmation(env):
    sec, adm = _client("sec@x.fr", "pw-sec"), _client("admin@x.fr", "pw-admin")
    sec.post("/api/dashboard/archiver/1")
    body = {"saison": "2025-2026", "confirmation": "2025-2026"}
    assert sec.post("/api/dashboard/purger", json=body).status_code == 403
    assert adm.post("/api/dashboard/purger", json=body).status_code == 409  # pas d'export
    s = adm.get("/api/dashboard/saisons").get_json()["saisons"]
    assert s == [{"saison": "2025-2026", "competitions": 1, "date_export": None,
                  "exporte_par": None, "purge_possible": False}]
    r = sec.get("/api/dashboard/export-saison/2025-2026")
    wb = load_workbook(io.BytesIO(r.data))
    assert wb.sheetnames == ["Compétitions", "Tireurs", "Arbitres"]
    assert wb["Tireurs"].max_row == 5  # entête + 4 qualifiés, confirmés ou non
    assert adm.get("/api/dashboard/saisons").get_json()["saisons"][0]["purge_possible"]
    assert adm.post("/api/dashboard/purger",
                    json={"saison": "2025-2026", "confirmation": "x"}).status_code == 400
    r = adm.post("/api/dashboard/purger", json=body)
    assert r.status_code == 200 and r.get_json()["competitions_supprimees"] == 1
    conn = get_connection(env)
    assert conn.execute("SELECT COUNT(*) FROM competition WHERE id=1").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM qualifie WHERE competition_id=1").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM confirmation WHERE competition_id=1").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM club").fetchone()[0] == 2  # référentiel conservé
    assert conn.execute("SELECT COUNT(*) FROM competition WHERE id=2").fetchone()[0] == 1  # active intacte
    conn.close()


def test_archivage_apres_export_invalide_la_purge(env):
    conn = get_connection(env)
    archives.archiver(conn, 1)
    archives.export_saison(conn, "2025-2026", "a@x.fr")
    conn.execute("UPDATE archive_saison SET date_export='2000-01-01T00:00:00'")
    conn.commit()
    archives.archiver(conn, 2)
    with pytest.raises(archives.PurgeRefusee):
        archives.purger_saison(conn, "2025-2026", "a@x.fr")
    conn.close()


def test_reimport_desarchive(env):
    import import_selecge
    conn = get_connection(env)
    row = conn.execute("SELECT * FROM competition WHERE id=1").fetchone()
    archives.archiver(conn, 1)
    import_selecge.importer(conn, {"competition": {
        "nom": row["nom"], "categorie": row["categorie"], "format": row["format"],
        "date": row["date"]}, "qualifies": []})
    conn.commit()
    assert conn.execute("SELECT archivee FROM competition WHERE id=1").fetchone()[0] == 0
    conn.close()


def test_saisons_disponibles_courante_et_suivante(env):
    conn = get_connection(env)
    s = archives.saisons_disponibles(conn, today=datetime.date(2026, 12, 18))
    assert [x["saison"] for x in s] == ["2027-2028", "2026-2027", "2025-2026"]
    assert [x["competitions"] for x in s] == [0, 0, 5]
    assert [x["saison"] for x in s if x["courante"]] == ["2026-2027"]
    assert archives.saison_courante(datetime.date(2027, 9, 1)) == "2027-2028"
    conn.close()


def test_api_dashboard_filtre_saison(env):
    c = _client("sec@x.fr", "pw-sec")
    d = c.get("/api/dashboard").get_json()
    assert d["saison_courante"] == archives.saison_courante()
    assert len(d["competitions"]) == 5
    assert len(c.get("/api/dashboard?saison=2025-2026").get_json()["competitions"]) == 5
    assert c.get("/api/dashboard?saison=2030-2031").get_json()["competitions"] == []


@pytest.mark.parametrize("texte,attendu", [
    ("2026-06-14", datetime.date(2026, 6, 14)),
    ("14/06/2026", datetime.date(2026, 6, 14)),
    ("7/6/26", datetime.date(2026, 6, 7)),
    ("samedi 12 décembre 2026", datetime.date(2026, 12, 12)),
    ("vendredi 23 mai 2025", datetime.date(2025, 5, 23)),
    ("1er mars 2027", datetime.date(2027, 3, 1)),
    ("3 juillet 2026", datetime.date(2026, 7, 3)),
    ("3 juil. 2026", datetime.date(2026, 7, 3)),
    ("13 et 14 juin 2026", datetime.date(2026, 6, 13)),
    ("13-14/06/2026", datetime.date(2026, 6, 13)),
    ("", None), ("à définir", None), ("31/02/2026", None),
])
def test_parse_date_formats_selecge(texte, attendu):
    assert archives.parse_date(texte) == attendu


def test_saison_avec_date_francaise():
    # Bug 2026-12-18 : les dates SelecGE (texte libre) tombaient en « sans date ».
    assert archives.saison_de("samedi 12 décembre 2026") == "2026-2027"
    assert archives.saison_de(None, "vendredi 27 novembre 2026") == "2026-2027"


def test_rappel_avec_date_limite_francaise(env):
    conn = get_connection(env)
    conn.execute("UPDATE competition SET date_limite='vendredi 8 janvier 2027' WHERE id=1")
    conn.commit()
    cibles = rappels.clubs_a_relancer(conn, datetime.date(2027, 1, 1))  # J-7
    assert {c["club_nom"] for c in cibles if c["competition_nom"].startswith("Fête")} == {
        "C.E. de Châlons en Champagne", "CE. Romarimontain"}
    conn.close()


def test_veste_seulement_fete_des_jeunes():
    """Règle Clément 2026-12-18 : veste uniquement pour la Fête des Jeunes."""
    from champs import champs_tireur
    assert champs_tireur("M15", "Fete des Jeunes - Epee") [0]["key"] == "taille_veste"
    assert champs_tireur("M15", "Fête des jeunes — M15 équipes")[0]["key"] == "taille_veste"
    assert champs_tireur("M15", "1/4 Finale M15 Sabre") == []
    assert champs_tireur("M15", "Epreuve de zone") == []
    assert champs_tireur("V1", "Coupe Vétérans")[0]["key"] == "categorie_age"


def test_correction_quart_finale_sans_veste(env):
    conn = get_connection(env)
    conn.execute("UPDATE competition SET nom='1/4 Finale M15 Epee' WHERE id=1")
    conn.commit()
    conn.close()
    adm = _client("admin@x.fr", "pw-admin")
    qid = adm.get("/api/c/tok-chalons").get_json()["qualifies"][0]["id"]
    r = adm.post("/api/dashboard/corriger/1",
                 json={"participations": [{"qualifie_id": qid, "present": True}], "arbitres": []})
    assert r.status_code == 200


def test_export_saison_libelles_participation(env):
    """Libellés validés par Clément 2026-12-18 : Confirmé / Désisté / Sans réponse."""
    conn = get_connection(env)
    archives.archiver(conn, 1)
    wb = load_workbook(io.BytesIO(archives.export_saison(conn, "2025-2026", "a@x.fr")))
    ws = wb["Tireurs"]
    assert ws.cell(1, 8).value == "Participation"
    assert {ws.cell(r, 8).value for r in range(2, ws.max_row + 1)} == {"Sans réponse"}
    conn.close()
