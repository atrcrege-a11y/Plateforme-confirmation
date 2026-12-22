"""Tests des écarts entre deux envois SelecGE (audit du 22/12/2026, points 6, 9, 12, 13, 14)."""
import pytest

import app as app_module
import auth
import clubs
import mailer
import migrate
from db import get_connection

TOKEN = "admin-local"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLATEFORME_DB", str(tmp_path / "t.db"))
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    migrate.migrate()
    conn = get_connection()
    auth.creer_utilisateur(conn, "admin@x.fr", "Admin", "pw-admin", "admin")
    conn.close()
    app_module.app.config["TESTING"] = True
    c = app_module.app.test_client()
    c.post("/login", data={"email": "admin@x.fr", "mdp": "pw-admin"})
    return c


def _envoi(client, tireurs, date="31/01/2027", genre="HD"):
    """tireurs : « NOM Prénom/Club/genre »."""
    q = []
    for t in tireurs:
        ident, club, g = t.split("/")
        nom, prenom = ident.split(" ")
        q.append({"nom": nom, "prenom": prenom, "club": club, "genre": g})
    r = client.post(f"/api/import/{TOKEN}", json={
        "competition": {"nom": "1/4 Finale", "categorie": "M15", "arme": "sabre", "genre": genre,
                        "date": date, "date_limite": "15/01/2027"}, "qualifies": q})
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def _comps(client):
    return {c["id"]: c for c in client.get("/api/dashboard").get_json()["competitions"]}


def _tireurs(comp, absents=False):
    return sorted(t["nom"] for k in comp["clubs"] for t in k["attendus"]
                  if bool(t["absent_import"]) or not absents)


def _repondre(client, club, comp):
    k = next(k for k in comp["clubs"] if k["club"] == club)
    r = client.post(f"/api/confirm/{k['token']}", json={"participations": [
        {"qualifie_id": t["qualifie_id"], "present": True, "taille_veste": "M"}
        for t in k["attendus"]]})
    assert r.status_code == 201, r.get_json()
    return k


DEPART = ["A Léo/Metz/H", "B Max/Metz/H", "C Eva/Nancy/D"]


def test_tireur_absent_signale_puis_retire(client):
    comp_id = _envoi(client, DEPART)["competition_id"]
    _repondre(client, "Metz", _comps(client)[comp_id])
    assert _envoi(client, ["A Léo/Metz/H"])["qualifies_absents"] == 2
    comp = _comps(client)[comp_id]
    assert _tireurs(comp) == ["A", "B", "C"] and _tireurs(comp, absents=True) == ["B", "C"]
    ids = {t["nom"]: t["qualifie_id"] for k in comp["clubs"] for t in k["attendus"]}
    url = f"/api/dashboard/absents/{comp_id}"
    # « A » n'est pas absent : jamais retiré, même demandé
    r = client.post(url, json={"action": "retirer", "ids": list(ids.values())})
    assert r.get_json() == {"traites": 2}
    comp = _comps(client)[comp_id]
    assert _tireurs(comp) == ["A"] and [k["club"] for k in comp["clubs"]] == ["Metz"]
    assert comp["clubs"][0]["statut"] == "confirmee" and comp["tireurs_presents"] == 1


def test_absent_garde_ou_revenu(client):
    comp_id = _envoi(client, DEPART)["competition_id"]
    _envoi(client, DEPART[:1])
    _envoi(client, DEPART[:2])  # B revient
    comp = _comps(client)[comp_id]
    assert _tireurs(comp, absents=True) == ["C"]
    ids = [t["qualifie_id"] for k in comp["clubs"] for t in k["attendus"]]
    client.post(f"/api/dashboard/absents/{comp_id}", json={"action": "garder", "ids": ids})
    comp = _comps(client)[comp_id]
    assert _tireurs(comp, absents=True) == [] and _tireurs(comp) == ["A", "B", "C"]
    assert client.post(f"/api/dashboard/absents/{comp_id}", json={"action": "x", "ids": ids}).status_code == 400
    assert app_module.app.test_client().post(
        f"/api/dashboard/absents/{comp_id}", json={"action": "retirer", "ids": ids}).status_code == 401


def test_retrait_du_seul_repondu_repasse_en_attente(client):
    comp_id = _envoi(client, DEPART[1:2])["competition_id"]
    _repondre(client, "Metz", _comps(client)[comp_id])
    _envoi(client, DEPART[:1])
    b = next(t for t in _comps(client)[comp_id]["clubs"][0]["attendus"] if t["nom"] == "B")
    client.post(f"/api/dashboard/absents/{comp_id}", json={"action": "retirer", "ids": [b["qualifie_id"]]})
    assert _comps(client)[comp_id]["clubs"][0]["statut"] == "en_attente"


def test_envoi_partiel_ou_vide_ne_signale_pas_l_autre_genre(client):
    comp_id = _envoi(client, DEPART)["competition_id"]
    assert _envoi(client, ["A Léo/Metz/H"], genre="H")["qualifies_absents"] == 1
    assert _tireurs(_comps(client)[comp_id], absents=True) == ["B"]
    assert _envoi(client, [])["qualifies_absents"] == 0


def test_accent_corrige_garde_la_reponse(client):
    comp_id = _envoi(client, ["LEVY Leo/Metz/H"])["competition_id"]
    _repondre(client, "Metz", _comps(client)[comp_id])
    r = _envoi(client, ["LÉVY Léo/Metz/H"])
    assert r["qualifies_crees"] == 0 and r["qualifies_absents"] == 0
    t = _comps(client)[comp_id]["clubs"][0]["attendus"]
    assert len(t) == 1 and t[0]["nom"] == "LÉVY" and t[0]["prenom"] == "Léo" and t[0]["present"]


def test_report_de_date_garde_liens_et_reponses(client):
    anc = _envoi(client, DEPART)["competition_id"]
    k = _repondre(client, "Metz", _comps(client)[anc])
    nouv = _envoi(client, ["A Léo/Metz/H", "C Eva/Nancy/D", "D Tom/Toul/H"], date="07/02/2027")["competition_id"]
    comps = _comps(client)
    assert nouv != anc and comps[nouv]["ancienne_date"] == {"id": anc, "date": "31/01/2027"}
    assert comps[anc]["ancienne_date"] is None
    r = client.post(f"/api/dashboard/changement-date/{nouv}", json={"meme": True})
    assert r.status_code == 200, r.get_json()
    comps = _comps(client)
    assert list(comps) == [anc] and comps[anc]["date"] == "07/02/2027"
    metz = next(c for c in comps[anc]["clubs"] if c["club"] == "Metz")
    assert metz["token"] == k["token"] and metz["presents"] == 2
    assert _tireurs(comps[anc]) == ["A", "B", "C", "D"] and _tireurs(comps[anc], absents=True) == ["B"]
    # l'envoi suivant à la nouvelle date retrouve la compétition
    assert _envoi(client, DEPART, date="07/02/2027")["competition_id"] == anc


def test_report_refuse_si_la_nouvelle_a_des_reponses(client):
    _envoi(client, DEPART)
    nouv = _envoi(client, DEPART, date="07/02/2027")["competition_id"]
    _repondre(client, "Metz", _comps(client)[nouv])
    assert client.post(f"/api/dashboard/changement-date/{nouv}", json={"meme": True}).status_code == 409
    assert len(_comps(client)) == 2


def test_deux_competitions_differentes(client):
    _envoi(client, DEPART)
    nouv = _envoi(client, DEPART, date="07/02/2027")["competition_id"]
    client.post(f"/api/dashboard/changement-date/{nouv}", json={"meme": False})
    _envoi(client, DEPART, date="07/02/2027")
    comps = _comps(client)
    assert len(comps) == 2 and not any(c["ancienne_date"] for c in comps.values())


def test_club_renomme_reconnu(client):
    """Point 13 : l'ancien nom reste connu, à l'import SelecGE et à l'import Excel."""
    _envoi(client, DEPART)
    conn = get_connection()
    cid = conn.execute("SELECT id FROM club WHERE nom='Metz'").fetchone()[0]
    assert clubs.modifier(conn, cid, "", "metz@x.fr", "", nom="Cercle de Metz") == []
    r = _envoi(client, DEPART)
    assert r["clubs_crees"] == 0 and r["qualifies_crees"] == 0
    ap = clubs.apercu(conn, [{"ligne": 2, "nom": "METZ", "correspondant": "", "email": "metz@x.fr", "email2": ""}])
    assert ap["ajouts"] == [] and ap["identiques"] == 1 and ap["absents"] == ["Nancy"]
    # un nouveau club qui prend l'ancien nom est prioritaire
    nouveau, err = clubs.ajouter(conn, "Metz", "", "autre@x.fr", "")
    assert err == [] and nouveau != cid
    _envoi(client, ["Z Zoé/Metz/D"])
    assert conn.execute("SELECT club_id FROM qualifie WHERE nom='Z'").fetchone()[0] == nouveau
    conn.close()


def test_lien_bloque_si_adresse_provisoire(client, monkeypatch):
    comp_id = _envoi(client, DEPART)["competition_id"]
    envois = []
    monkeypatch.setattr(mailer, "_envoyer", lambda *a, **k: envois.append(a))
    k = _comps(client)[comp_id]["clubs"][0]
    assert k["a_renseigner"] is True
    r = client.post(f"/api/dashboard/envoyer-lien/{k['confirmation_id']}")
    assert r.status_code == 400 and "renseigner" in r.get_json()["error"] and envois == []
    assert _comps(client)[comp_id]["clubs"][0]["lien_envoye_le"] is None


def test_mail_en_echec_visible_au_tableau_de_bord(client, monkeypatch):
    """Point 9 : la réponse est gardée et l'échec du mail affiché, puis effacé au succès."""
    comp_id = _envoi(client, DEPART[:1])["competition_id"]
    conn = get_connection()
    conn.execute("UPDATE club SET email='metz@x.fr'")
    conn.commit()
    conn.close()
    res = {"sent": False, "dry_run": False, "recipients": [], "subject": "", "error": "quota Gmail"}
    monkeypatch.setattr(mailer, "_envoyer", lambda *a, **k: dict(res))
    k = _repondre(client, "Metz", _comps(client)[comp_id])
    vu = _comps(client)[comp_id]["clubs"][0]
    assert vu["statut"] == "confirmee" and vu["mail_objet"] == "Récapitulatif" and vu["mail_le"]
    assert vu["mail_erreur"] == "club : quota Gmail ; secrétariat : quota Gmail"
    res.update(sent=True, error=None)
    assert client.post(f"/api/dashboard/envoyer-lien/{k['confirmation_id']}").status_code == 200
    vu = _comps(client)[comp_id]["clubs"][0]
    assert vu["mail_objet"] == "Lien" and vu["mail_erreur"] is None


def test_adresse_refusee_en_partie(monkeypatch):
    class SMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def starttls(self, **k): pass
        def send_message(self, msg): return {"b@x.fr": (550, b"inconnue")}
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setattr(mailer.smtplib, "SMTP", SMTP)
    r = mailer._envoyer(["a@x.fr", "b@x.fr"], "s", "c")
    assert r["sent"] is True and r["error"] == "adresse refusée : b@x.fr"
