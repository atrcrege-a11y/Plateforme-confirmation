"""
Indiv + équipes du même événement réunis (Clément, 2026-12-21, option 2) :
détection des sélections liées, page commune (API), un seul mail au club
(envoi du lien et relances), rien à changer côté SelecGE.
"""
import datetime
import os
import tempfile

import pytest

import migrate
import auth
import import_selecge
import mailer
import rappels
from db import get_connection
from evenement import confirmations_liees
import app as app_module


def _comp(nom, fmt, date, arme="epee", categorie="M20", date_limite="2027-03-05"):
    return {"nom": nom, "categorie": categorie, "format": fmt, "arme": arme,
            "genre": "H", "date": date, "lieu": "Tarbes", "date_limite": date_limite,
            "arbitres_requis": 0, "type_arbitrage": "none", "source_arbitres": "aucun"}


def _importer(conn, comp, clubs):
    qs = [{"nom": f"NOM{i}", "prenom": "P", "club": c, "rang": i + 1, "genre": "H",
           "equipe": "N1 — Hommes" if comp["format"] == "equipe" else None}
          for i, c in enumerate(clubs)]
    import_selecge.importer(conn, {"competition": comp, "qualifies": qs})


@pytest.fixture()
def env():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["PLATEFORME_DB"] = path
    migrate.migrate(path)
    conn = get_connection(path)
    _importer(conn, _comp("CDF M20 épée indiv", "individuel", "2027-03-20"), ["Strasbourg", "Metz"])
    _importer(conn, _comp("CDF M20 épée équipes", "equipe", "2027-03-21"), ["Strasbourg"])
    _importer(conn, _comp("CDF M20 sabre équipes", "equipe", "2027-03-21", arme="sabre"), ["Strasbourg"])
    _importer(conn, _comp("Circuit M20 épée équipes", "equipe", "2027-03-28"), ["Strasbourg"])
    conn.execute("UPDATE club SET email = 'club@x.fr', email2 = NULL")
    auth.creer_utilisateur(conn, "admin@x.fr", "Admin", "pw-admin", "admin")
    conn.commit()
    yield conn
    conn.close()
    os.environ.pop("PLATEFORME_DB", None)
    os.remove(path)


def _conf(conn, comp_nom, club="Strasbourg"):
    return conn.execute(
        "SELECT cf.id, cf.token FROM confirmation cf JOIN competition co ON co.id = cf.competition_id "
        "JOIN club cl ON cl.id = cf.club_id WHERE co.nom = ? AND cl.nom = ?", (comp_nom, club)).fetchone()


def test_liees_meme_categorie_arme_dates_proches(env):
    indiv = _conf(env, "CDF M20 épée indiv")
    noms = [l["competition_nom"] for l in confirmations_liees(env, indiv["id"])]
    # sabre (autre arme) et circuit (8 jours d'écart) exclus
    assert noms == ["CDF M20 épée équipes"]
    eq = _conf(env, "CDF M20 épée équipes")
    assert [l["competition_nom"] for l in confirmations_liees(env, eq["id"])] == ["CDF M20 épée indiv"]
    # Metz n'a pas d'équipe : rien de lié
    assert confirmations_liees(env, _conf(env, "CDF M20 épée indiv", "Metz")["id"]) == []


def test_liee_archivee_ignoree(env):
    env.execute("UPDATE competition SET archivee = 1 WHERE nom = 'CDF M20 épée équipes'")
    assert confirmations_liees(env, _conf(env, "CDF M20 épée indiv")["id"]) == []


def test_api_page_expose_les_liees(env):
    c = app_module.app.test_client()
    tok = _conf(env, "CDF M20 épée équipes")["token"]
    liees = c.get(f"/api/c/{tok}").get_json()["liees"]
    assert liees == [{"token": _conf(env, "CDF M20 épée indiv")["token"],
                      "competition_nom": "CDF M20 épée indiv", "format": "individuel"}]


def test_envoyer_lien_un_seul_mail_pour_indiv_et_equipes(env, monkeypatch):
    envois = []
    monkeypatch.setattr(mailer, "_envoyer", lambda dest, sujet, corps, html=None: envois.append(
        (sujet, corps, html)) or {"sent": True, "dry_run": False, "recipients": dest,
                                  "subject": sujet, "error": None})
    c = app_module.app.test_client()
    c.post("/login", data={"email": "admin@x.fr", "mdp": "pw-admin"})
    indiv, eq = _conf(env, "CDF M20 épée indiv"), _conf(env, "CDF M20 épée équipes")
    r = c.post(f"/api/dashboard/envoyer-lien/{eq['id']}")  # clic sur la ligne équipes
    assert r.status_code == 200, r.get_json()
    assert sorted(r.get_json()["confirmations"]) == sorted([indiv["id"], eq["id"]])
    assert len(envois) == 1
    sujet, corps, html = envois[0]
    assert sujet == "[LREGE] Confirmez vos tireurs — CDF M20 épée indiv + CDF M20 épée équipes"
    # un seul lien : celui de l'individuel (la page affiche aussi les équipes)
    assert f"/c/{indiv['token']}" in corps and f"/c/{eq['token']}" not in corps
    assert "CDF M20 épée équipes" in html
    marques = env.execute("SELECT COUNT(*) FROM confirmation WHERE id IN (?, ?) AND lien_envoye_le "
                          "IS NOT NULL", (indiv["id"], eq["id"])).fetchone()[0]
    assert marques == 2


def test_relance_commune(env, monkeypatch):
    envois = []
    monkeypatch.setattr(mailer, "_envoyer", lambda dest, sujet, corps, html=None: envois.append(
        sujet) or {"sent": False, "dry_run": True, "recipients": dest, "subject": sujet, "error": None})
    jour = datetime.date(2027, 3, 5) - datetime.timedelta(days=7)
    res = rappels.envoyer_rappels(env, today=jour, url="http://x")
    # Strasbourg : indiv + équipes épée = 1 mail ; Metz (indiv) = 1 mail
    assert "[Rappel LREGE] Confirmation attendue — CDF M20 épée indiv + CDF M20 épée équipes" in envois
    assert sum("CDF M20 épée équipes" in s for s in envois) == 1
    assert len(res) == len(envois)


def test_relance_commune_avec_une_selection_partielle(env, monkeypatch):
    """Indiv répondu en partie + équipes en attente : un seul mail, manquants de l'indiv listés."""
    _importer(env, _comp("CDF M20 épée indiv", "individuel", "2027-03-20"), ["Strasbourg"])
    indiv = _conf(env, "CDF M20 épée indiv")
    q0 = env.execute("SELECT q.id FROM qualifie q JOIN club c ON c.id = q.club_id "
                     "JOIN competition co ON co.id = q.competition_id "
                     "WHERE co.nom = 'CDF M20 épée indiv' AND c.nom = 'Strasbourg'").fetchone()["id"]
    env.execute("INSERT INTO qualifie(competition_id, club_id, nom, prenom, genre) "
                "SELECT competition_id, club_id, 'OUBLIE', 'Ana', 'H' FROM qualifie WHERE id = ?", (q0,))
    env.execute("INSERT INTO participation_tireur(confirmation_id, qualifie_id, present) "
                "VALUES (?,?,1)", (indiv["id"], q0))
    env.execute("UPDATE confirmation SET statut = 'confirmee' WHERE id = ?", (indiv["id"],))
    envois = []
    monkeypatch.setattr(mailer, "_envoyer", lambda dest, sujet, corps, html=None: envois.append(
        corps) or {"sent": True, "dry_run": False, "recipients": dest, "subject": sujet, "error": None})
    rappels.envoyer_rappels(env, today=datetime.date(2027, 2, 26), url="http://x")
    communs = [c for c in envois if "CDF M20 épée équipes" in c]
    assert len(communs) == 1
    assert "Tireurs sans réponse — CDF M20 épée indiv :\n- Ana OUBLIE" in communs[0]
