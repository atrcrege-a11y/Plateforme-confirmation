"""
Tests rappels automatiques (3.2) — fenêtre J-10/J-7/J-3, exclusion des confirmés,
envoi best-effort dry-run.
"""
import datetime
import os
import tempfile

import pytest

import migrate
import seed_demo
from db import get_connection
import rappels
import mailer


@pytest.fixture()
def conn():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    migrate.migrate(path)
    c = get_connection(path)
    seed_demo.seed(c)
    yield c
    c.close()
    os.remove(path)


def test_fenetre_j7(conn):
    # comp1 date_limite = 2026-04-24 ; today = J-7
    today = datetime.date(2026, 4, 17)
    cibles = rappels.clubs_a_relancer(conn, today)
    assert {c["token"] for c in cibles} == {"tok-chalons", "tok-romari"}
    assert all(c["jours_restants"] == 7 for c in cibles)


def test_hors_fenetre_aucune(conn):
    for jour in (datetime.date(2026, 4, 13), datetime.date(2026, 4, 24)):  # J-11, jour J
        assert not [c for c in rappels.clubs_a_relancer(conn, jour)
                    if c["token"] in ("tok-chalons", "tok-romari")]


def _faux_smtp(monkeypatch, erreur=None):
    envois = []
    monkeypatch.setattr(mailer, "_envoyer", lambda dest, sujet, corps, html=None: envois.append(
        dest) or {"sent": not erreur, "dry_run": False, "recipients": dest,
                  "subject": sujet, "error": erreur})
    return envois


def test_relance_une_seule_fois_et_rattrapee(conn, monkeypatch):
    """Point 8 : deux appels le même jour = un envoi ; jour manqué ou échec = rattrapé."""
    conn.execute("UPDATE competition SET archivee=1 WHERE id<>1")
    J = lambda n: datetime.date(2026, 4, 24) - datetime.timedelta(days=n)
    envois = _faux_smtp(monkeypatch, erreur="SMTP en panne")
    assert len(rappels.envoyer_rappels(conn, today=J(10))) == 2
    assert conn.execute("SELECT mail_erreur FROM confirmation WHERE id=1").fetchone()[0] \
        == "club : SMTP en panne"
    envois = _faux_smtp(monkeypatch)
    assert len(rappels.envoyer_rappels(conn, today=J(9))) == 2   # échec d'hier rattrapé
    assert conn.execute("SELECT mail_erreur FROM confirmation WHERE id=1").fetchone()[0] is None
    assert rappels.envoyer_rappels(conn, today=J(9)) == []       # 2e appel : rien
    assert rappels.envoyer_rappels(conn, today=J(8)) == []
    assert len(rappels.envoyer_rappels(conn, today=J(5))) == 2   # J-7 manqué
    assert len(rappels.envoyer_rappels(conn, today=J(3))) == 2
    assert rappels.envoyer_rappels(conn, today=J(1)) == [] and len(envois) == 6
    # date limite reportée : les relances repartent
    conn.execute("UPDATE competition SET date_limite='2026-05-24' WHERE id=1")
    assert len(rappels.clubs_a_relancer(conn, datetime.date(2026, 5, 14))) == 2


def test_pas_de_rattrapage_si_club_vient_d_etre_prevenu(conn):
    conn.execute("UPDATE competition SET archivee=1 WHERE id<>1")
    conn.execute("UPDATE confirmation SET lien_envoye_le='2026-04-18T09:00:00' WHERE id=1")
    conn.execute("UPDATE confirmation SET cree_le='2026-04-18T09:00:00' WHERE id=2")
    assert rappels.clubs_a_relancer(conn, datetime.date(2026, 4, 19)) == []   # J-5
    assert len(rappels.clubs_a_relancer(conn, datetime.date(2026, 4, 21))) == 2  # J-3


def test_adresse_provisoire_jamais_relancee(conn, monkeypatch):
    """Point 14 : l'adresse provisoire n'est pas celle du club, rien ne part."""
    import clubs
    envois = _faux_smtp(monkeypatch)
    conn.execute("UPDATE club SET email=? WHERE id=1", (clubs.placeholder(),))
    res = rappels.envoyer_rappels(conn, today=datetime.date(2026, 4, 17))
    assert [r["sent"] for r in res if r["token"] == "tok-chalons"] == [False]
    assert len(envois) == 1 and clubs.placeholder() not in envois[0]
    conn.execute("UPDATE club SET email2='vrai@club.fr' WHERE id=1")
    rappels.envoyer_rappels(conn, today=datetime.date(2026, 4, 17))
    assert envois[1] == ["vrai@club.fr"]


def _repondre(conn, token, sauf=0):
    """Valide la confirmation en répondant pour tous les tireurs, sauf les `sauf` derniers."""
    cf = conn.execute("SELECT * FROM confirmation WHERE token=?", (token,)).fetchone()
    qs = conn.execute("SELECT id, prenom, nom FROM qualifie WHERE competition_id=? AND club_id=? "
                      "ORDER BY id", (cf["competition_id"], cf["club_id"])).fetchall()
    assert len(qs) > sauf
    for n, q in enumerate(qs[:len(qs) - sauf]):
        conn.execute("INSERT INTO participation_tireur(confirmation_id, qualifie_id, present) "
                     "VALUES (?,?,?)", (cf["id"], q["id"], n % 2))  # désisté = répondu aussi
    conn.execute("UPDATE confirmation SET statut='confirmee' WHERE id=?", (cf["id"],))
    conn.commit()
    return [f"{q['prenom']} {q['nom']}" for q in qs[len(qs) - sauf:]] if sauf else []


def test_confirmes_exclus(conn):
    _repondre(conn, "tok-chalons")
    cibles = rappels.clubs_a_relancer(conn, datetime.date(2026, 4, 17))
    assert {c["token"] for c in cibles} == {"tok-romari"}


def test_club_partiel_relance(conn, monkeypatch):
    """Réponse partielle : relancé, avec les seuls tireurs restés « Sans réponse »."""
    manquants = _repondre(conn, "tok-chalons", sauf=1)
    envois = []
    monkeypatch.setattr(mailer, "_envoyer", lambda dest, sujet, corps, html=None: envois.append(
        (corps, html)) or {"sent": True, "dry_run": False, "recipients": dest,
                           "subject": sujet, "error": None})
    res = rappels.envoyer_rappels(conn, today=datetime.date(2026, 4, 17), url="http://x")
    assert [r["manquants"] for r in res if r["token"] == "tok-chalons"] == [manquants]
    assert [r["manquants"] for r in res if r["token"] == "tok-romari"] == [[]]
    corps, html = next(e for e in envois if "/c/tok-chalons" in e[0])
    for texte in (corps, html):
        assert "Tireurs sans réponse" in texte and manquants[0] in texte
        assert "pas encore confirmée" not in texte
    corps, _ = next(e for e in envois if "/c/tok-romari" in e[0])
    assert "pas encore confirmée" in corps and "Tireurs sans réponse" not in corps


def test_envoyer_rappels_dry_run(conn):
    os.environ.pop("SMTP_HOST", None)  # pas de SMTP -> dry-run
    res = rappels.envoyer_rappels(conn, today=datetime.date(2026, 4, 17),
                                  url="https://confirm.crege.fr")
    assert len(res) == 2
    assert all(r["dry_run"] and not r["sent"] for r in res)
    assert all(r["lien"].startswith("https://confirm.crege.fr/c/") for r in res)


def test_message_rappel_contenu():
    sujet, corps = mailer.construire_rappel(
        "Nancy", "CDF M15", "2026-04-24", 7, "https://x/c/tok")
    assert "CDF M15" in sujet
    assert "24/04/2026" in corps and "J-7" in corps and "https://x/c/tok" in corps  # date au format français
