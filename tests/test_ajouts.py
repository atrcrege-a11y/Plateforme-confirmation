"""Tireurs ajoutés à la main par le secrétariat (épreuves open, Clément, 2026-12-22)."""
import pytest

import migrate
from db import get_connection
from tests.test_reprise import _comps, _envoi, _repondre, _tireurs, client  # noqa: F401


def _club(nom, creer=False):
    conn = get_connection()
    if creer:
        conn.execute("INSERT INTO club(nom, email) VALUES (?, 'c@x.fr')", (nom,))
        conn.commit()
    cid = conn.execute("SELECT id FROM club WHERE nom=?", (nom,)).fetchone()["id"]
    conn.close()
    return cid


def _ajout(client, comp_id, club="Reims", **kw):
    return client.post(f"/api/dashboard/tireurs/{comp_id}", json={
        "club_id": _club(club), "nom": "Durand", "prenom": "Zoé", "genre": "D", **kw})


@pytest.fixture()
def comp(client):  # noqa: F811
    return _envoi(client, ["MARTIN Luc/Reims/H", "PETIT Eva/Metz/D"])["competition_id"]


def _ligne(client, comp_id, club="Reims"):  # noqa: F811
    return next(k for k in _comps(client)[comp_id]["clubs"] if k["club"] == club)


def test_ajout_visible_et_confirmable_par_le_club(client, comp):  # noqa: F811
    r = _ajout(client, comp)
    assert r.status_code == 201 and r.get_json()["club_ajoute"] is False
    k = _ligne(client, comp)
    t = next(t for t in k["attendus"] if t["nom"] == "DURAND")
    assert (t["genre"], t["section"], t["ajoute_par"], t["saisi"]) == (
        "D", "Ajout secrétariat", "admin@x.fr", False)
    _repondre(client, "Reims", _comps(client)[comp])
    assert _ligne(client, comp)["presents"] == 2


def test_club_hors_selection_recoit_un_lien(client, comp):  # noqa: F811
    _club("Toul", creer=True)
    assert _ajout(client, comp, "Toul").get_json()["club_ajoute"] is True
    k = _ligne(client, comp, "Toul")
    page = client.get(f"/api/c/{k['token']}").get_json()
    assert [q["nom"] for q in page["qualifies"] if q["mine"]] == ["DURAND"]


def test_reimport_ne_signale_pas_l_ajout(client, comp):  # noqa: F811
    _ajout(client, comp)
    assert _envoi(client, ["PETIT Eva/Metz/D"])["qualifies_absents"] == 1
    assert _tireurs(_comps(client)[comp], absents=True) == ["MARTIN"]
    # SelecGE l'envoie enfin : même ligne, il redevient un tireur de la sélection
    _envoi(client, ["DURAND Zoe/Reims/D", "PETIT Eva/Metz/D"])
    assert _tireurs(_comps(client)[comp]).count("DURAND") == 1
    assert _envoi(client, ["PETIT Eva/Metz/D"])["qualifies_absents"] == 2


def test_report_de_date_conserve_les_ajouts(client, comp):  # noqa: F811
    _ajout(client, comp)
    neuf = _envoi(client, ["MARTIN Luc/Reims/H", "PETIT Eva/Metz/D"], date="07/02/2027")["competition_id"]
    _ajout(client, neuf, "Metz", nom="Roux", prenom="Lia")
    assert client.post(f"/api/dashboard/changement-date/{neuf}", json={"meme": True}).status_code == 200
    c = _comps(client)[comp]
    assert _tireurs(c) == ["DURAND", "MARTIN", "PETIT", "ROUX"] and _tireurs(c, absents=True) == []
    assert sum(bool(t["ajoute_par"]) for k in c["clubs"] for t in k["attendus"]) == 2


def test_ajout_confirme_garde_les_reponses_et_invalide_la_page_ouverte(client, comp):  # noqa: F811
    k = _repondre(client, "Reims", _comps(client)[comp])
    page = client.get(f"/api/c/{k['token']}").get_json()
    assert _ajout(client, comp, presence="oui").status_code == 201
    assert _ligne(client, comp)["presents"] == 2
    r = client.post(f"/api/confirm/{k['token']}", json={"version": page["version"], "participations": [
        {"qualifie_id": k["attendus"][0]["qualifie_id"], "present": True}]})
    assert r.status_code == 409 and _ligne(client, comp)["presents"] == 2


def test_retrait_limite_aux_ajouts(client, comp):  # noqa: F811
    qid = _ajout(client, comp).get_json()["qualifie_id"]
    martin = next(t["qualifie_id"] for t in _ligne(client, comp)["attendus"] if t["nom"] == "MARTIN")
    r = client.post(f"/api/dashboard/absents/{comp}", json={"ids": [qid, martin], "action": "retirer"})
    assert r.get_json()["traites"] == 1
    assert _tireurs(_comps(client)[comp]) == ["MARTIN", "PETIT"]


def test_doublons(client, comp):  # noqa: F811
    r = _ajout(client, comp, nom="martin", prenom="LUC", genre="H")
    assert r.status_code == 409 and not r.get_json()["a_confirmer"]
    r = _ajout(client, comp, "Metz", nom="Martin", prenom="Luc", genre="H")
    assert r.status_code == 409 and r.get_json()["a_confirmer"]
    assert _ajout(client, comp, "Metz", nom="Martin", prenom="Luc", genre="H", forcer=True).status_code == 201


@pytest.mark.parametrize("kw", [{"nom": " "}, {"prenom": ""}, {"nom": 3}, {"nom": "x" * 101}, {"genre": ""},
                                {"club_id": None}, {"club_id": 999}, {"presence": "zz"}])
def test_saisies_refusees(client, comp, kw):  # noqa: F811
    assert _ajout(client, comp, **kw).status_code == 400
    assert _tireurs(_comps(client)[comp]) == ["MARTIN", "PETIT"]


def test_champ_obligatoire_et_competitions_exclues(client, comp):  # noqa: F811
    conn = get_connection()
    conn.execute("UPDATE competition SET nom='Fête des Jeunes'"); conn.commit()
    assert _ajout(client, comp, presence="oui").status_code == 400
    assert _ajout(client, comp, presence="oui", taille_veste="M").status_code == 201
    conn.execute("UPDATE competition SET format='equipe'"); conn.commit()
    assert _ajout(client, comp, nom="A").status_code == 409
    conn.execute("UPDATE competition SET format='individuel', archivee=1"); conn.commit(); conn.close()
    assert _ajout(client, comp, nom="A").status_code == 409
    assert _ajout(client, 999).status_code == 404
    client.get("/logout")
    assert _ajout(client, comp, nom="A").status_code == 401


def test_migration_v13(client):  # noqa: F811
    conn = get_connection()
    for c in ("ajoute_par", "ajoute_le"):
        conn.execute(f"ALTER TABLE qualifie DROP COLUMN {c}")
    conn.execute("PRAGMA user_version = 12"); conn.commit()
    assert migrate.migrate() == migrate.SCHEMA_VERSION
    cols = [r[1] for r in conn.execute("PRAGMA table_info(qualifie)")]
    conn.close()
    assert "ajoute_par" in cols and "ajoute_le" in cols
