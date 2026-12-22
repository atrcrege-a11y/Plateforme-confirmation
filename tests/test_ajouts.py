"""Tireurs ajoutés à la main par le secrétariat (épreuves open, Clément, 2026-12-22)."""
import pytest

import migrate
from db import get_connection
from tests.test_reprise import TOKEN, _comps, _repondre, _tireurs, client  # noqa: F401

QUOTA, OPEN = "TIREURS QUALIFIES -- QUOTA LREGE", "EPREUVE OPEN -- TIREURS DU CLASSEMENT REGIONAL"
RAPPEL = (f"Hommes\n• {QUOTA}\n  Quota LREGE Grand Est : 15 places\n\n"
          f"Dames\n• {OPEN}\n  Epreuve open : pas de quota")


def _envoi(client, tireurs, date="31/01/2027", sections=None, rappel=RAPPEL, **comp):
    """Hommes à quota, Dames open, comme le « 1/4 Finale » réel."""
    sections = sections or {"H": QUOTA, "D": OPEN}
    q = []
    for t in tireurs:
        ident, club, g = t.split("/")
        nom, prenom = ident.split(" ")
        q.append({"nom": nom, "prenom": prenom, "club": club, "genre": g, "section": sections[g]})
    r = client.post(f"/api/import/{TOKEN}", json={
        "competition": {"nom": "1/4 Finale", "categorie": "M15", "arme": "sabre", "genre": "HD",
                        "date": date, "date_limite": "15/01/2027", "rappel": rappel, **comp},
        "qualifies": q})
    assert r.status_code == 201, r.get_json()
    return r.get_json()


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
        "club_id": _club(club), "nom": "Durand", "prenom": "Zoé", "genre": "D", "section": OPEN, **kw})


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
        "D", OPEN, "admin@x.fr", False)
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
    r = _ajout(client, comp, "Metz", nom="petit", prenom="EVA")
    assert r.status_code == 409 and not r.get_json()["a_confirmer"]
    r = _ajout(client, comp, nom="Petit", prenom="Eva")
    assert r.status_code == 409 and r.get_json()["a_confirmer"]
    assert _ajout(client, comp, nom="Petit", prenom="Eva", forcer=True).status_code == 201


def test_hommes_a_quota_dames_open(client, comp):  # noqa: F811
    assert _comps(client)[comp]["epreuves_open"] == [{"genre": "D", "section": OPEN}]
    for section in (QUOTA, OPEN):
        r = _ajout(client, comp, genre="H", section=section, forcer=True)
        assert r.status_code == 409 and "quota" in r.get_json()["error"]
    assert _ajout(client, comp, section="Inventée").status_code == 400
    assert _tireurs(_comps(client)[comp]) == ["MARTIN", "PETIT"]


def test_tout_a_quota_ou_sans_information(client):  # noqa: F811
    for nom, sections in (("A", {"H": QUOTA, "D": QUOTA}), ("B", {"H": None, "D": None})):
        cid = _envoi(client, ["MARTIN Luc/Reims/H", "PETIT Eva/Reims/D"], nom=nom,
                     sections=sections, rappel="")["competition_id"]
        assert _comps(client)[cid]["epreuves_open"] == []
        assert _ajout(client, cid).status_code == 409


def test_open_indique_par_le_rappel(client):  # noqa: F811
    """Sabre M17/M20 : « open » n'est écrit que sous le titre de la section N2."""
    n2 = "TIREURS QUALIFIÉS -- N2 (LISTE NATIONALE FFE)"
    rappel = (f"Hommes\n• {n2}\n  Compétition open -- sous condition d'avoir participé à une épreuve"
              f"\n• TIREURS REMPLAÇANTS\n  En cas de désistement\n\nDames\n• {n2}\n  Liste FFE")
    cid = _envoi(client, ["MARTIN Luc/Reims/H", "PETIT Eva/Metz/D"], sections={"H": n2, "D": n2},
                 rappel=rappel)["competition_id"]
    assert _comps(client)[cid]["epreuves_open"] == [{"genre": "H", "section": n2}]


def test_veterans_open_par_categorie(client):  # noqa: F811
    """Épée Hommes : V1 à quota, V4 open, dans la même compétition."""
    v1, v4 = "Quota LREGE (régional) — V1", "Open (référence) — V4"
    cid = _envoi(client, ["MARTIN Luc/Reims/H"], sections={"H": v1}, rappel="")["competition_id"]
    conn = get_connection()
    conn.execute("INSERT INTO qualifie(competition_id,club_id,nom,prenom,genre,section) "
                 "SELECT competition_id,club_id,'VIEUX','Paul','H',? FROM qualifie", (v4,))
    conn.commit(); conn.close()
    assert _ajout(client, cid, genre="H", section=v1).status_code == 400
    assert _ajout(client, cid, genre="H", section=v4).status_code == 201


def test_reimport_devenu_quota_ou_titre_accentue(client, comp):  # noqa: F811
    _ajout(client, comp)
    accents = "ÉPREUVE OPEN -- TIREURS DU CLASSEMENT RÉGIONAL"
    _envoi(client, ["MARTIN Luc/Reims/H", "PETIT Eva/Metz/D"], sections={"H": QUOTA, "D": accents})
    t = next(t for t in _ligne(client, comp)["attendus"] if t["nom"] == "DURAND")
    assert t["section"] == accents
    _envoi(client, ["MARTIN Luc/Reims/H", "PETIT Eva/Metz/D"], sections={"H": QUOTA, "D": QUOTA},
           rappel="Quota pour tous")
    assert _ajout(client, comp, nom="Autre", section=accents).status_code == 409


@pytest.mark.parametrize("kw", [{"nom": " "}, {"prenom": ""}, {"nom": 3}, {"nom": "x" * 101}, {"genre": ""}, {"section": None},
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
