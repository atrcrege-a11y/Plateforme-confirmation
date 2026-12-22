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
    today = datetime.date(2026, 4, 18)  # J-6, pas dans (10,7,3)
    assert rappels.clubs_a_relancer(conn, today) == []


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
