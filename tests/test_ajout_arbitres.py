"""Arbitres ajoutés en dépannage par le secrétariat (Clément, 2026-12-22)."""
import io

import pytest
from openpyxl import load_workbook

import mailer
from db import get_connection
from tests.test_ajouts import _envoi, _ligne
from tests.test_reprise import client  # noqa: F401

LEA = {"nom": "Durand", "prenom": "Léa", "club": "Reims", "niveau": "regional"}


@pytest.fixture()
def comp(client):  # noqa: F811
    return _envoi(client, ["MARTIN Luc/Reims/H", "PETIT Eva/Metz/D"])["competition_id"]


def _ajout(client, comp, pour="Reims", **kw):  # noqa: F811
    conf = _ligne(client, comp, pour)["confirmation_id"]
    return client.post(f"/api/dashboard/arbitres/{conf}", json={**LEA, **kw})


def _noms(client, comp, club="Reims"):  # noqa: F811
    return [a["nom"] for a in _ligne(client, comp, club)["liste_arbitres"]]


def test_ajout_meme_a_quota_visible_partout_sans_mail(client, comp, monkeypatch):  # noqa: F811
    """Reims n'a que des Hommes, à quota ; le club reste en attente et l'export a l'arbitre."""
    monkeypatch.setattr(mailer, "_envoyer", lambda *a, **k: pytest.fail("mail envoyé"))
    assert _ajout(client, comp).status_code == 201
    k = _ligne(client, comp)
    assert (_noms(client, comp), k["statut"], k["corrige_par"]) == (["DURAND"], "en_attente", "admin@x.fr")
    page = client.get(f"/api/c/{k['token']}").get_json()
    assert page["arbitres"] == [{**LEA, "nom": "DURAND"}]
    wb = load_workbook(io.BytesIO(client.get(f"/api/dashboard/export/{comp}").data))
    assert [c.value for c in wb["Arbitres"][2]][:3] == ["Reims", "DURAND", "Léa"]


def test_page_club_deja_ouverte_n_efface_pas_l_ajout(client, comp):  # noqa: F811
    k = _ligne(client, comp)
    avant = client.get(f"/api/c/{k['token']}").get_json()
    _ajout(client, comp)
    envoi = {"participations": [{"qualifie_id": k["attendus"][0]["qualifie_id"], "present": True}],
             "arbitres": [], "version": avant["version"]}
    assert client.post(f"/api/confirm/{k['token']}", json=envoi).status_code == 409
    assert _noms(client, comp) == ["DURAND"]


def test_doublons(client, comp):  # noqa: F811
    _ajout(client, comp)
    r = _ajout(client, comp, nom="DURAND", prenom="lea", forcer=True)
    assert r.status_code == 409 and not r.get_json()["a_confirmer"]
    r = _ajout(client, comp, "Metz")
    assert r.status_code == 409 and r.get_json()["a_confirmer"]
    assert _ajout(client, comp, "Metz", forcer=True).status_code == 201


@pytest.mark.parametrize("faux", [{"nom": " "}, {"prenom": "-"}, {"club": ""}, {"niveau": ""},
                                  {"niveau": "B"}, {"nom": 3}, {"nom": "x" * 101}])
def test_saisies_refusees(client, comp, faux):  # noqa: F811
    assert _ajout(client, comp, **faux).status_code == 400
    assert _noms(client, comp) == []


def test_retirer(client, comp):  # noqa: F811
    aid = _ajout(client, comp).get_json()["arbitre_id"]
    url = f"/api/dashboard/arbitres/{aid}/retirer"
    assert client.post(url).status_code == 200 and _noms(client, comp) == []
    assert client.post(url).status_code == 404


def test_archivee_inconnue_et_non_connecte(client, comp):  # noqa: F811
    aid = _ajout(client, comp).get_json()["arbitre_id"]
    conf = _ligne(client, comp)["confirmation_id"]
    conn = get_connection()
    conn.execute("UPDATE competition SET archivee=1"); conn.commit(); conn.close()
    assert client.post(f"/api/dashboard/arbitres/{conf}", json=LEA).status_code == 409
    assert client.post(f"/api/dashboard/arbitres/{aid}/retirer").status_code == 409
    assert client.post("/api/dashboard/arbitres/999", json=LEA).status_code == 404
    client.get("/logout")
    assert client.post(f"/api/dashboard/arbitres/{conf}", json=LEA).status_code == 401
    assert client.post(f"/api/dashboard/arbitres/{aid}/retirer").status_code == 401
