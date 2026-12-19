"""
Tests routes 2.2 — lecture + enregistrement + CLOISONNEMENT par club.
Base temporaire isolée + Flask test client.
"""
import os
import tempfile

import pytest

import migrate
import seed_demo
from db import get_connection
import app as app_module


@pytest.fixture()
def client():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["PLATEFORME_DB"] = path  # get_connection() lit l'env à chaque appel
    migrate.migrate(path)
    conn = get_connection(path)
    seed_demo.seed(conn)
    conn.close()
    app_module.app.config["TESTING"] = True
    yield app_module.app.test_client()
    os.environ.pop("PLATEFORME_DB", None)
    os.remove(path)


def test_lecture_scope_par_club(client):
    r = client.get("/api/c/tok-chalons")
    assert r.status_code == 200
    data = r.get_json()
    assert data["club"]["nom"].startswith("C.E. de Châlons")
    # Châlons voit tous les qualifiés, mais seuls les siens ont mine=True
    mine = [q for q in data["qualifies"] if q["mine"]]
    pas_mine = [q for q in data["qualifies"] if not q["mine"]]
    assert {q["nom"] for q in mine} == {"JANER", "WILLEM"}
    assert {q["nom"] for q in pas_mine} == {"HOPFNER", "CLAUDE DESCHASEAUX"}


def test_token_invalide_404(client):
    assert client.get("/api/c/inconnu").status_code == 404


def test_page_html_rendue(client):
    # la page /c/<token> est servie en HTML (le JS appelle ensuite /api/c/<token>)
    r = client.get("/c/tok-chalons")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "tok-chalons" in html and "/static/arbitres.js" in html


def test_m15_champ_veste(client):
    data = client.get("/api/c/tok-chalons").get_json()
    assert [c["key"] for c in data["competition"]["champs"]] == ["taille_veste"]


def test_confirmer_ses_tireurs(client):
    # qualifie ids de Châlons : récupère via GET
    data = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in data["qualifies"] if q["mine"]]
    body = {"confirme_par_email": "chalons@x.fr",
            "participations": [{"qualifie_id": mine[0], "present": True, "taille_veste": "M"},
                               {"qualifie_id": mine[1], "present": False}]}
    r = client.post("/api/confirm/tok-chalons", json=body)
    assert r.status_code == 201
    assert r.get_json()["tireurs_enregistres"] == 2
    # statut passé à confirmee
    assert client.get("/api/c/tok-chalons").get_json()["statut"] == "confirmee"


def test_cloisonnement_refus_autre_club(client):
    # Châlons tente d'écrire sur un tireur de Romarimontain (HOPFNER)
    data = client.get("/api/c/tok-chalons").get_json()
    autre = [q["id"] for q in data["qualifies"] if not q["mine"]][0]
    r = client.post("/api/confirm/tok-chalons",
                    json={"participations": [{"qualifie_id": autre, "present": True, "taille_veste": "M"}]})
    assert r.status_code == 403


def test_veste_obligatoire_si_present(client):
    data = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in data["qualifies"] if q["mine"]][0]
    r = client.post("/api/confirm/tok-chalons",
                    json={"participations": [{"qualifie_id": mine, "present": True}]})
    assert r.status_code == 400


def test_niveau_arbitre_invalide(client):
    data = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in data["qualifies"] if q["mine"]][0]
    r = client.post("/api/confirm/tok-chalons",
                    json={"participations": [{"qualifie_id": mine, "present": False}],
                          "arbitres": [{"nom": "X", "prenom": "Y", "club": "Z", "niveau": "B"}]})
    assert r.status_code == 400


def test_veterans_champs_et_arbitres(client):
    data = client.get("/api/c/tok-vet-chalons").get_json()
    keys = [c["key"] for c in data["competition"]["champs"]]
    assert keys == ["categorie_age"]               # catégorie d'âge, pas veste
    assert data["arbitrage"]["arbitres_requis_nombre"] == 1   # master
    mine = [q["id"] for q in data["qualifies"] if q["mine"]]
    # présent sans catégorie d'âge -> 400
    r = client.post("/api/confirm/tok-vet-chalons", json={
        "participations": [{"qualifie_id": mine[0], "present": True}],
        "arbitres": [{"nom": "A", "prenom": "B", "club": "C", "niveau": "national"}]})
    assert r.status_code == 400
    # complet -> 201
    r2 = client.post("/api/confirm/tok-vet-chalons", json={
        "participations": [{"qualifie_id": mine[0], "present": True, "categorie_age": "V1-V2"},
                           {"qualifie_id": mine[1], "present": False}],
        "arbitres": [{"nom": "A", "prenom": "B", "club": "C", "niveau": "national"}]})
    assert r2.status_code == 201


def test_individuel_sections_et_arbitrage(client):
    data = client.get("/api/c/tok-indiv-chalons").get_json()
    assert data["competition"]["format"] == "individuel"
    assert data["competition"]["champs"] == []          # Senior : pas de champ par tireur
    # sections distinctes parmi les qualifiés du club
    sections = {q["section"] for q in data["qualifies"] if q["mine"]}
    assert sections == {"Qualifiés", "Remplaçants 1-5"}
    # standard, 4 qualifiés club -> 1 arbitre
    assert data["arbitrage"]["arbitres_requis_nombre"] == 1
    mine = [q["id"] for q in data["qualifies"] if q["mine"]]
    r = client.post("/api/confirm/tok-indiv-chalons", json={
        "participations": [{"qualifie_id": i, "present": True} for i in mine],
        "arbitres": [{"nom": "A", "prenom": "B", "club": "C", "niveau": "regional"}]})
    assert r.status_code == 201


def test_m20_equipe_simple(client):
    data = client.get("/api/c/tok-m20-chalons").get_json()
    assert data["competition"]["format"] == "equipe"
    assert data["competition"]["champs"] == []          # aucun champ extra
    assert data["arbitrage"]["arbitres_requis_nombre"] == 0
    mine = [q["id"] for q in data["qualifies"] if q["mine"]]
    # présence seule, sans champ ni arbitre -> 201
    r = client.post("/api/confirm/tok-m20-chalons", json={
        "participations": [{"qualifie_id": i, "present": True} for i in mine]})
    assert r.status_code == 201


def test_hd_genre_et_vrai_club(client):
    # M15 individuel HD : genre porté par tireur + nom de club exposé + cloisonnement
    data = client.get("/api/c/tok-hd-chalons").get_json()
    assert data["competition"]["genre"] == "HD"
    genres = {q["genre"] for q in data["qualifies"]}
    assert genres == {"H", "D"}                      # onglets H/D possibles
    # vrai club exposé pour chaque tireur (plus de mention générique)
    assert all(q.get("club") for q in data["qualifies"])
    autres = [q for q in data["qualifies"] if not q["mine"]]
    assert {q["club"] for q in autres} == {"CE. Romarimontain"}
    mine = {q["nom"] for q in data["qualifies"] if q["mine"]}
    assert mine == {"MARTIN", "BERNARD"}             # seulement les tireurs de Châlons
    # rang affiché avec préfixe conservé (CL NAT / CL GE)
    labels = {q["nom"]: q["rang_label"] for q in data["qualifies"]}
    assert labels["MARTIN"] == "CL NAT 1" and labels["DUBOIS"] == "CL GE 3"


def test_accuse_club_envoye_au_club(client):
    data = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in data["qualifies"] if q["mine"]]
    body = {"confirme_par_email": "chalons@x.fr",
            "participations": [{"qualifie_id": mine[0], "present": True, "taille_veste": "M"}]}
    r = client.post("/api/confirm/tok-chalons", json=body)
    assert r.status_code == 201
    ac = r.get_json()["accuse_club"]
    # l'accusé part vers l'email du club (dry-run en test, pas de SMTP)
    assert ac["dry_run"] is True and ac["sent"] is False
    assert ac["recipients"] == ["chalons@x.fr"]


def test_modification_relance_un_mail(client):
    data = client.get("/api/c/tok-chalons").get_json()
    mine = [q["id"] for q in data["qualifies"] if q["mine"]]
    body = {"participations": [{"qualifie_id": mine[0], "present": True, "taille_veste": "M"}]}
    r1 = client.post("/api/confirm/tok-chalons", json=body)
    assert r1.get_json()["modification"] is False   # 1re fois = confirmation
    r2 = client.post("/api/confirm/tok-chalons", json=body)
    assert r2.get_json()["modification"] is True     # 2e fois = modification


def test_statut_des_autres_clubs_et_seuils(client):
    # Romarimontain confirme HOPFNER → Châlons voit « confirme » (statut seul)
    rom = client.get("/api/c/tok-romari").get_json()
    hop = next(q for q in rom["qualifies"] if q["mine"] and q["nom"] == "HOPFNER")
    r = client.post("/api/confirm/tok-romari", json={
        "confirme_par_email": "r@x.fr",
        "participations": [{"qualifie_id": hop["id"], "present": True, "taille_veste": "M"}]})
    assert r.status_code == 201, r.get_json()
    data = client.get("/api/c/tok-chalons").get_json()
    st = {q["nom"]: q["statut_autre"] for q in data["qualifies"]}
    assert st["HOPFNER"] == "confirme"
    assert st["CLAUDE DESCHASEAUX"] == "sans_reponse"
    assert st["JANER"] is None                      # son propre tireur
    autre = next(q for q in data["qualifies"] if q["nom"] == "HOPFNER")
    assert "taille_veste" not in autre or not autre.get("taille_veste")
    arb = data["arbitrage"]
    assert "seuil1" in arb and "seuil2" in arb


def test_club_envoi_vide_refuse(client):
    r = client.post("/api/confirm/tok-chalons", json={"participations": []})
    assert r.status_code == 400
    assert client.get("/api/c/tok-chalons").get_json()["statut"] == "en_attente"


def test_recap_club_inclut_les_tireurs_sans_reponse(client, monkeypatch):
    import routes.confirm as rc
    vu = {}
    monkeypatch.setattr(rc, "notifier_accuse_club",
                        lambda comp, club, dest, tireurs, arb, **k: (vu.setdefault("t", tireurs),
                        {"sent": False, "dry_run": True, "recipients": [], "error": None})[1])
    data = client.get("/api/c/tok-chalons").get_json()
    mine = [q for q in data["qualifies"] if q["mine"]]
    client.post("/api/confirm/tok-chalons", json={"participations": [
        {"qualifie_id": mine[0]["id"], "present": True, "taille_veste": "M"}]})
    etats = {t["nom"]: t["present"] for t in vu["t"]}
    assert etats == {mine[0]["nom"]: True, mine[1]["nom"]: None}


def test_reponse_confirmation_detaillee(client):
    """Écran de fin club : la réponse donne le détail par tireur, les arbitres et la date limite."""
    data = client.get("/api/c/tok-chalons").get_json()
    mine = [q for q in data["qualifies"] if q["mine"]]
    r = client.post("/api/confirm/tok-chalons", json={
        "participations": [{"qualifie_id": mine[0]["id"], "present": True, "taille_veste": "M"},
                           {"qualifie_id": mine[1]["id"], "present": False}]})
    res = r.get_json()
    assert r.status_code == 201
    assert [t["present"] for t in res["tireurs"]].count(True) == 1
    assert [t["present"] for t in res["tireurs"]].count(False) == 1
    confirme = next(t for t in res["tireurs"] if t["present"])
    assert confirme["nom"] == mine[0]["nom"] and confirme["taille_veste"] == "M"
    assert res["arbitres"] == [] and res["date_limite"] == data["competition"]["date_limite"]


def test_page_alerte_tireurs_sans_reponse(client):
    """Régression 19/12/2026 (test Soig) : valider depuis l'onglet Hommes envoyait tout
    sans signaler les filles restées « Sans réponse ». La page compte les tireurs à
    renseigner par onglet et alerte avant l'envoi."""
    html = client.get("/c/tok-hd-chalons").get_data(as_text=True)
    assert 'id="alerte"' in html and "function majOnglets" in html
    assert "if(att.length && force !== true){ alerteSansReponse(att); return; }" in html
    assert "Envoyer quand même" in html
