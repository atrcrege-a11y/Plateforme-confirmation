"""Tests dashboard — auth session, agrégat, détail tireurs, export xlsx."""
import io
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
    conn.close()
    app_module.app.config["TESTING"] = True
    c = app_module.app.test_client()
    c.post("/login", data={"email": "admin@x.fr", "mdp": "pw-admin"})  # admin connecté
    yield c
    os.environ.pop("PLATEFORME_DB", None)
    os.remove(path)


def test_agregat_non_cloisonne_et_progression(client):
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    assert comp1["clubs_total"] == 2
    assert comp1["clubs_confirmes"] == 0 and comp1["clubs_en_attente"] == 2
    g = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in g["qualifies"] if q["mine"]]
    client.post("/api/confirm/tok-chalons", json={
        "participations": [{"qualifie_id": mine[0], "present": True, "taille_veste": "M"},
                           {"qualifie_id": mine[1], "present": False}]})
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    assert comp1["clubs_confirmes"] == 1 and comp1["clubs_en_attente"] == 1
    assert comp1["tireurs_presents"] == 1


def test_detail_tireurs_par_club(client):
    g = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in g["qualifies"] if q["mine"]]
    client.post("/api/confirm/tok-chalons", json={
        "participations": [{"qualifie_id": mine[0], "present": True, "taille_veste": "M"},
                           {"qualifie_id": mine[1], "present": False}]})
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    club = next(k for k in comp1["clubs"] if k["statut"] == "confirmee")
    assert len(club["tireurs"]) == 2
    present = next(t for t in club["tireurs"] if t["present"])
    assert present["taille_veste"] == "M" and present["nom"]
    assert any(not t["present"] for t in club["tireurs"])
    en_attente = next(k for k in comp1["clubs"] if k["statut"] != "confirmee")
    assert en_attente["tireurs"] == []


def test_export_xlsx(client):
    g = client.get("/api/c/tok-vet-chalons").get_json()
    mine = [q["id"] for q in g["qualifies"] if q["mine"]]
    client.post("/api/confirm/tok-vet-chalons", json={
        "participations": [{"qualifie_id": mine[0], "present": True, "categorie_age": "V1-V2"},
                           {"qualifie_id": mine[1], "present": False}],
        "arbitres": [{"nom": "A", "prenom": "B", "club": "C", "niveau": "national"}]})
    r = client.get("/api/dashboard/export/2")
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["Content-Type"]
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(r.data))
    assert wb.sheetnames == ["Tireurs", "Arbitres"]
    assert wb["Tireurs"].max_row == 3
    assert wb["Arbitres"].max_row == 2
    assert wb["Arbitres"].cell(2, 5).value == "national"


def test_roster_attendus_et_arme_genre(client):
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    # champs de regroupement exposés
    assert "arme" in comp1 and "genre" in comp1
    # avant toute confirmation : attendus présents, rien de saisi
    chalons = next(k for k in comp1["clubs"] if k["club"].startswith("C.E. de Châlons"))
    assert chalons["attendus_total"] == 2
    assert len(chalons["attendus"]) == 2
    assert all(a["saisi"] is False and a["present"] is None for a in chalons["attendus"])
    # après confirmation : le roster reflète la saisie, attendus_total inchangé
    g = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in g["qualifies"] if q["mine"]]
    client.post("/api/confirm/tok-chalons", json={
        "participations": [{"qualifie_id": mine[0], "present": True, "taille_veste": "M"},
                           {"qualifie_id": mine[1], "present": False}]})
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    chalons = next(k for k in comp1["clubs"] if k["club"].startswith("C.E. de Châlons"))
    assert chalons["attendus_total"] == 2
    assert all(a["saisi"] for a in chalons["attendus"])
    assert sum(1 for a in chalons["attendus"] if a["present"]) == 1


def test_correction_manuelle_tracee(client):
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    club = next(k for k in comp1["clubs"] if len(k["attendus"]) >= 2)
    cid = club["confirmation_id"]
    qids = [a["qualifie_id"] for a in club["attendus"]]
    r = client.post(f"/api/dashboard/corriger/{cid}", json={"participations": [
        {"qualifie_id": qids[0], "present": True, "taille_veste": "M"},
        {"qualifie_id": qids[1], "present": False},
    ]})
    assert r.status_code == 200
    assert r.get_json()["corrige_par"] == "admin@x.fr"
    data2 = client.get("/api/dashboard").get_json()
    comp1b = next(c for c in data2["competitions"] if c["id"] == 1)
    clubb = next(k for k in comp1b["clubs"] if k["confirmation_id"] == cid)
    assert clubb["statut"] == "confirmee"
    assert clubb["corrige_par"] == "admin@x.fr" and clubb["date_correction"]
    assert not clubb["confirme_par_email"]  # PAS une auto-confirmation club
    assert clubb["presents"] == 1


def test_correction_respecte_cloisonnement(client):
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    clubs = [k for k in comp1["clubs"] if k["attendus"]]
    cid_a = clubs[0]["confirmation_id"]
    qid_autre_club = clubs[1]["attendus"][0]["qualifie_id"]
    r = client.post(f"/api/dashboard/corriger/{cid_a}", json={
        "participations": [{"qualifie_id": qid_autre_club, "present": False}]})
    assert r.status_code == 403


def test_correction_exige_connexion(client):
    client.get("/logout")
    r = client.post("/api/dashboard/corriger/1", json={"participations": []})
    assert r.status_code == 401


def test_correction_erreur_400_lisible(client):
    """Bug 2026-12-18 : le dashboard affichait « Erreur : 400 » sans motif."""
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)  # M15
    club = comp1["clubs"][0]
    qid = club["attendus"][0]["qualifie_id"]
    r = client.post(f"/api/dashboard/corriger/{club['confirmation_id']}",
                    json={"participations": [{"qualifie_id": qid, "present": True}], "arbitres": []})
    assert r.status_code == 400
    assert r.get_json()["error"] == "Veste manquante pour un tireur confirmé"


def test_suivi_expose_genre_et_rang_label(client):
    """SuiviGE (2026-12-18) : séparer H/D et trier par classement."""
    from db import get_connection
    conn = get_connection(os.environ["PLATEFORME_DB"])
    conn.execute("UPDATE qualifie SET genre='D', rang_label='CL GE 3' WHERE id=1")
    conn.commit(); conn.close()
    comps = client.get("/api/dashboard").get_json()["competitions"]
    att = [a for c in comps for k in c["clubs"] for a in k["attendus"]]
    q1 = next(a for a in att if a["qualifie_id"] == 1)
    assert q1["genre"] == "D" and q1["rang_label"] == "CL GE 3"
    assert all("genre" in a and "rang_label" in a for a in att)


def test_correction_sans_reponse(client):
    """Clément 2026-12-18 : remettre un tireur en « Sans réponse » (aucune saisie)."""
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    club = comp1["clubs"][0]
    ids = [a["qualifie_id"] for a in club["attendus"]]
    # 1er tireur confirmé, les autres non envoyés = Sans réponse
    client.post(f"/api/dashboard/corriger/{club['confirmation_id']}",
                json={"participations": [{"qualifie_id": ids[0], "present": True,
                                          "taille_veste": "M"}], "arbitres": []})
    data = client.get("/api/dashboard").get_json()
    att = next(c for c in data["competitions"] if c["id"] == 1)["clubs"][0]["attendus"]
    assert att[0]["saisi"] and att[0]["present"] == 1
    assert all(not a["saisi"] for a in att[1:])
    import dashboard as dash
    from db import get_connection
    conn = get_connection(os.environ["PLATEFORME_DB"])
    tireurs, _ = dash.participations_export(conn, 1)
    conn.close()
    assert len(tireurs) == len(ids) and sum(t["present"] is None for t in tireurs) == len(ids) - 1


def test_correction_tout_sans_reponse_repasse_en_attente(client):
    # Clément 2026-12-18 : tous les tireurs « Sans réponse » → statut en attente
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    club = next(k for k in comp1["clubs"] if len(k["attendus"]) >= 2)
    cid = club["confirmation_id"]
    qid = club["attendus"][0]["qualifie_id"]
    client.post(f"/api/dashboard/corriger/{cid}", json={"participations": [
        {"qualifie_id": qid, "present": False}]})
    r = client.post(f"/api/dashboard/corriger/{cid}", json={"participations": []})
    assert r.status_code == 200 and r.get_json()["statut"] == "en_attente"
    data2 = client.get("/api/dashboard").get_json()
    clubb = next(k for k in next(c for c in data2["competitions"] if c["id"] == 1)["clubs"]
                 if k["confirmation_id"] == cid)
    assert clubb["statut"] == "en_attente"
    assert not any(a["saisi"] for a in clubb["attendus"])


def test_rappel_saisi_au_tableau_de_bord_visible_par_le_club(client):
    r = client.post("/api/dashboard/rappel/1", json={"rappel": "  2 places quota LREGE  "})
    assert r.status_code == 200
    comp1 = next(c for c in client.get("/api/dashboard").get_json()["competitions"] if c["id"] == 1)
    assert comp1["rappel"] == "2 places quota LREGE"
    assert client.get("/api/c/tok-chalons").get_json()["competition"]["rappel"] == "2 places quota LREGE"
    assert client.post("/api/dashboard/rappel/999", json={"rappel": "x"}).status_code == 404


def _conf_id(client, token):
    data = client.get("/api/dashboard").get_json()
    for c in data["competitions"]:
        for k in c["clubs"]:
            if k["token"] == token:
                return k
    raise AssertionError(token)


def test_envoyer_lien_au_club(client, monkeypatch):
    """Bouton « Envoyer le lien » : mail au club avec son lien, date d'envoi gardée."""
    import mailer
    envois = []

    def faux_envoi(dest, sujet, corps, html=None):
        envois.append((dest, sujet, corps, html))
        return {"sent": True, "dry_run": False, "recipients": dest, "subject": sujet, "error": None}

    monkeypatch.setattr(mailer, "_envoyer", faux_envoi)
    k = _conf_id(client, "tok-chalons")
    assert k["lien_envoye_le"] is None
    r = client.post(f"/api/dashboard/envoyer-lien/{k['confirmation_id']}")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["sent"] is True
    dest, sujet, corps, html = envois[0]
    assert dest == [a for a in (k["email"], k["email2"]) if a]
    assert "/c/tok-chalons" in corps and "/c/tok-chalons" in html
    assert "Je valide mes tireurs ici" in html
    k2 = _conf_id(client, "tok-chalons")
    assert k2["lien_envoye_le"] and k2["lien_envoye_par"] == "admin@x.fr"


def test_envoyer_lien_dry_run_ne_marque_pas(client):
    k = _conf_id(client, "tok-chalons")
    r = client.post(f"/api/dashboard/envoyer-lien/{k['confirmation_id']}")
    assert r.status_code == 200 and r.get_json()["dry_run"] is True
    assert _conf_id(client, "tok-chalons")["lien_envoye_le"] is None


def test_envoyer_lien_refuse_sans_session_et_archivee(client):
    import app as app_module
    k = _conf_id(client, "tok-chalons")
    anonyme = app_module.app.test_client()
    assert anonyme.post(f"/api/dashboard/envoyer-lien/{k['confirmation_id']}").status_code in (401, 403)
    client.post("/api/dashboard/archiver/1")
    assert client.post(f"/api/dashboard/envoyer-lien/{k['confirmation_id']}").status_code == 409
    assert client.post("/api/dashboard/envoyer-lien/99999").status_code == 404


def test_tableau_clubs_trois_colonnes_et_statut_partiel(client):
    """Tableau plus clair (19/12/2026) : Confirmés / Désistés / Sans réponse, statut Partiel,
    plus de colonne « Par ». Les compteurs viennent de attendus[].saisi / present."""
    html = client.get("/dashboard").get_data(as_text=True)
    assert "<th style=\"text-align:center\">Sans réponse</th>" in html
    assert '"Partiel"' in html and "<th>Par</th>" not in html
    g = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in g["qualifies"] if q["mine"]]
    client.post("/api/confirm/tok-chalons", json={"participations": [{"qualifie_id": mine[0], "present": False}]})
    comp1 = next(c for c in client.get("/api/dashboard").get_json()["competitions"] if c["id"] == 1)
    k = next(k for k in comp1["clubs"] if k["token"] == "tok-chalons")
    assert k["statut"] == "confirmee"
    assert sum(1 for t in k["attendus"] if t["saisi"] and not t["present"]) == 1
    assert sum(1 for t in k["attendus"] if not t["saisi"]) == 1


def test_dashboard_liste_les_arbitres_et_correction_les_garde(client):
    """Clément 2026-12-19 : noms des arbitres au tableau de bord ;
    « ✎ Modifier » (sans clé arbitres) ne doit plus les effacer."""
    from db import get_connection
    data = client.get("/api/dashboard").get_json()
    comp1 = next(c for c in data["competitions"] if c["id"] == 1)
    club = comp1["clubs"][0]
    cid = club["confirmation_id"]
    conn = get_connection(os.environ["PLATEFORME_DB"])
    conn.execute("INSERT INTO arbitre(confirmation_id, nom, prenom, club, niveau) "
                 "VALUES (?, 'DURAND', 'Léa', 'Metz', 'regional_formation')", (cid,))
    conn.commit(); conn.close()
    k = next(c for c in client.get("/api/dashboard").get_json()["competitions"]
             if c["id"] == 1)["clubs"][0]
    assert k["arbitres"] == len(k["liste_arbitres"]) >= 1
    a = next(a for a in k["liste_arbitres"] if a["nom"] == "DURAND")
    assert a["prenom"] == "Léa" and a["niveau_label"] == "Régional en formation"
    r = client.post(f"/api/dashboard/corriger/{cid}", json={"participations": []})
    assert r.status_code == 200
    k2 = next(c for c in client.get("/api/dashboard").get_json()["competitions"]
              if c["id"] == 1)["clubs"][0]
    assert any(a["nom"] == "DURAND" for a in k2["liste_arbitres"])
