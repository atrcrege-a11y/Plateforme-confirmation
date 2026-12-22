"""Copie de la base pour la sauvegarde Google Drive : accès protégé, copie restaurable."""
import hashlib
import os
import shutil
import sqlite3
import subprocess

import pytest

import app as app_module
import migrate
import seed_demo
from db import get_connection

JETON = "jeton-de-test-pour-la-sauvegarde"
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    base = str(tmp_path / "base.db")
    monkeypatch.setenv("PLATEFORME_DB", base)
    monkeypatch.setenv("SAUVEGARDE_TOKEN", JETON)
    migrate.migrate(base)
    conn = get_connection(base)
    seed_demo.seed(conn)
    conn.close()
    return app_module.app.test_client()


def _get(client, jeton=JETON):
    return client.get("/api/sauvegarde", headers={"X-Sauvegarde-Token": jeton} if jeton else {})


def _contenu(chemin):
    conn = sqlite3.connect(chemin)
    try:
        return list(conn.iterdump()), conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def test_copie_restaurable_a_l_identique(client, tmp_path):
    # une saisie en cours, non validée, ne doit ni bloquer la copie ni s'y trouver
    ecriture = get_connection()
    ecriture.execute("INSERT INTO club(nom, email) VALUES ('EN COURS', 'x@x.fr')")
    r = _get(client)
    ecriture.rollback()
    ecriture.close()
    assert r.status_code == 200
    assert r.headers["X-Sauvegarde-SHA256"] == hashlib.sha256(r.data).hexdigest()
    assert r.headers["Cache-Control"] == "no-store"
    restauree = tmp_path / "restauree.db"
    restauree.write_bytes(r.data)
    assert _contenu(restauree) == _contenu(os.environ["PLATEFORME_DB"])
    os.environ["PLATEFORME_DB"] = str(restauree)  # le site tourne sur la copie
    assert client.get("/api/c/tok-chalons").status_code == 200


def test_acces_refuse(client, monkeypatch):
    for jeton in (None, "", "faux", "é", "admin-local"):
        assert _get(client, jeton).status_code == 404
    assert client.get(f"/api/sauvegarde?token={JETON}").status_code == 404
    for faible in ("", "court", "CHANGEME-jeton-de-sauvegarde-secret"):
        monkeypatch.setenv("SAUVEGARDE_TOKEN", faible)
        assert _get(client, faible).status_code == 404
    monkeypatch.delenv("SAUVEGARDE_TOKEN")
    assert _get(client, "").status_code == 404


@pytest.mark.skipif(not shutil.which("node"), reason="node absent")
def test_script_google():
    r = subprocess.run(["node", os.path.join(RACINE, "outils", "sauvegarde_drive.test.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
