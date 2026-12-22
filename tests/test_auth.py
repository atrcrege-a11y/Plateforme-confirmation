"""Tests authentification — login, rôles, protection dashboard."""
import os
import tempfile

import pytest

import migrate
import seed_demo
import auth
from db import get_connection
import app as app_module


@pytest.fixture()
def client():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["PLATEFORME_DB"] = path
    migrate.migrate(path)
    conn = get_connection(path)
    seed_demo.seed(conn)
    auth.creer_utilisateur(conn, "admin@x.fr", "Admin", "pw-admin", "admin")
    auth.creer_utilisateur(conn, "secr@x.fr", "Secrétariat", "pw-secr", "secretariat")
    conn.close()
    app_module.app.config["TESTING"] = True
    yield app_module.app.test_client()
    os.environ.pop("PLATEFORME_DB", None)
    os.remove(path)


def _login(client, email, mdp):
    return client.post("/login", data={"email": email, "mdp": mdp})


def test_dashboard_exige_connexion(client):
    # API non connecté -> 401 ; page non connectée -> redirection /login
    assert client.get("/api/dashboard").status_code == 401
    r = client.get("/dashboard")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_login_mauvais_identifiants(client):
    r = _login(client, "admin@x.fr", "mauvais")
    assert r.status_code == 200 and "incorrect" in r.get_data(as_text=True).lower()
    assert client.get("/api/dashboard").status_code == 401


def test_login_admin_puis_acces(client):
    r = _login(client, "admin@x.fr", "pw-admin")
    assert r.status_code == 302
    assert client.get("/api/dashboard").status_code == 200


def test_secretariat_voit_dashboard_et_export(client):
    _login(client, "secr@x.fr", "pw-secr")
    assert client.get("/api/dashboard").status_code == 200
    # confirme une compétition puis vérifie l'export accessible au secrétariat
    g = client.get("/api/c/tok-vet-chalons").get_json()
    mine = [q["id"] for q in g["qualifies"] if q["mine"]]
    client.post("/api/confirm/tok-vet-chalons", json={
        "participations": [{"qualifie_id": mine[0], "present": True, "categorie_age": "V1-V2"}]})
    assert client.get("/api/dashboard/export/2").status_code == 200


def test_logout(client):
    _login(client, "admin@x.fr", "pw-admin")
    assert client.get("/api/dashboard").status_code == 200
    client.get("/logout")
    assert client.get("/api/dashboard").status_code == 401


def _ip(client, ip, mdp="faux"):
    return client.post("/login", data={"email": "admin@x.fr", "mdp": mdp},
                       headers={"X-Real-IP": ip}).status_code


def test_blocage_apres_echecs(client, monkeypatch):
    """Point 10 : 5 échecs = blocage de l'adresse IP, 30 = blocage du compte."""
    assert [_ip(client, "1.1.1.1") for _ in range(6)] == [200] * 5 + [429]
    assert _ip(client, "1.1.1.1", "pw-admin") == 429      # même avec le bon mot de passe
    assert _ip(client, "2.2.2.2", "pw-admin") == 302      # le vrai utilisateur n'est pas gêné
    for n in range(25):
        assert _ip(client, f"3.3.3.{n}") == 200
    assert _ip(client, "2.2.2.2", "pw-admin") == 429
    reel = auth.time.time
    monkeypatch.setattr(auth.time, "time", lambda: reel() + auth.FENETRE_ECHECS + 1)
    assert _ip(client, "1.1.1.1", "pw-admin") == 302


def test_compte_supprime_ou_modifie_coupe_la_session(client):
    """Point 11 : le compte est relu en base à chaque requête."""
    _login(client, "admin@x.fr", "pw-admin")
    conn = get_connection()
    conn.execute("UPDATE utilisateur SET role='secretariat' WHERE email='admin@x.fr'")
    conn.commit()
    assert client.post("/api/dashboard/purger", json={}).status_code == 403
    conn.execute("DELETE FROM utilisateur WHERE email='admin@x.fr'")
    conn.commit()
    conn.close()
    assert client.get("/api/dashboard").status_code == 401
    assert client.get("/dashboard").status_code == 302


def test_changer_son_mot_de_passe(client):
    autre = app_module.app.test_client()
    assert client.get("/mot-de-passe").status_code == 302
    for c in (client, autre):
        _login(c, "admin@x.fr", "pw-admin")

    def changer(actuel, nouveau, encore=None):
        return client.post("/mot-de-passe", data={
            "actuel": actuel, "nouveau": nouveau, "encore": encore or nouveau}).get_data(as_text=True)
    assert "actuel est incorrect" in changer("faux", "nouveau-mdp-1")
    assert "au moins 10" in changer("pw-admin", "court")
    assert "différents" in changer("pw-admin", "nouveau-mdp-1", "nouveau-mdp-2")
    assert client.get("/api/dashboard").status_code == 200
    assert "est changé" in changer("pw-admin", "nouveau-mdp-1")
    assert client.get("/api/dashboard").status_code == 200   # cette session reste ouverte
    assert autre.get("/api/dashboard").status_code == 401    # les autres sont coupées
    assert _login(autre, "admin@x.fr", "pw-admin").status_code == 200
    assert _login(autre, "admin@x.fr", "nouveau-mdp-1").status_code == 302


@pytest.mark.parametrize("suite,attendu", [
    ("/clubs", "/clubs"), ("//pirate.fr", "/dashboard"), ("https://pirate.fr", "/dashboard"),
    ("/\\pirate.fr", "/dashboard"), ("/\t/pirate.fr", "/dashboard")])
def test_redirection_apres_connexion_reste_sur_le_site(client, suite, attendu):
    r = client.post("/login", query_string={"next": suite},
                    data={"email": "admin@x.fr", "mdp": "pw-admin"})
    assert r.headers["Location"] == attendu


def test_email_insensible_casse(client):
    assert _login(client, "ADMIN@X.FR", "pw-admin").status_code == 302
