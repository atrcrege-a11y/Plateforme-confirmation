"""reprise.py — Écarts entre un nouvel envoi SelecGE et ce qui est déjà en ligne.

Rien n'est supprimé ni fusionné automatiquement : le tableau de bord pose la
question et le secrétariat décide (audit du 22/12/2026, points 6 et 12).
"""
from archives import saison_de
from clubs import cle
from import_selecge import _canon_arme, _ensure_confirmation, _upsert_qualifie, marquer_absents


class RepriseRefusee(Exception):
    pass


def _absents(conn, comp_id, ids, ou_ajoutes=False):
    ids = {i for i in ids if isinstance(i, int)}
    return [r for r in conn.execute(
        "SELECT id, club_id FROM qualifie WHERE competition_id=? AND (absent_import IS NOT NULL"
        + (" OR ajoute_par IS NOT NULL)" if ou_ajoutes else ")"),
        (comp_id,)).fetchall() if r["id"] in ids]


def garder(conn, comp_id, ids):
    lignes = _absents(conn, comp_id, ids)
    conn.executemany("UPDATE qualifie SET absent_import=NULL WHERE id=?",
                     [(r["id"],) for r in lignes])
    conn.commit()
    return len(lignes)


def retirer(conn, comp_id, ids):
    """Retire des tireurs absents du dernier envoi ou ajoutés à la main, avec leur
    réponse. Les tireurs de la sélection SelecGE en cours sont ignorés. Un club sans
    aucun autre tireur quitte la compétition."""
    lignes = _absents(conn, comp_id, ids, ou_ajoutes=True)
    for r in lignes:
        conn.execute("DELETE FROM participation_tireur WHERE qualifie_id=?", (r["id"],))
        conn.execute("DELETE FROM qualifie WHERE id=?", (r["id"],))
    for club_id in {r["club_id"] for r in lignes}:
        cle_conf = (comp_id, club_id)
        if not conn.execute("SELECT 1 FROM qualifie WHERE competition_id=? AND club_id=?",
                            cle_conf).fetchone():
            conn.execute("DELETE FROM confirmation WHERE competition_id=? AND club_id=?", cle_conf)
        else:  # plus aucune réponse : le club est de nouveau en attente
            conn.execute(
                "UPDATE confirmation SET statut='en_attente' WHERE competition_id=? AND club_id=? "
                "AND NOT EXISTS (SELECT 1 FROM participation_tireur pt "
                "                WHERE pt.confirmation_id = confirmation.id)", cle_conf)
    conn.commit()
    return len(lignes)


def _identite(c):
    return (cle(c["nom"]), cle(c["categorie"]), c["format"], _canon_arme(c["arme"]) or "",
            saison_de(c["date"], c["date_limite"]))


def changements_de_date(conn):
    """{id de la nouvelle compétition: ancienne} : même nom, catégorie, format, arme
    et saison, mais date différente. Sauf « compétition différente » déjà répondu."""
    vues, out = {}, {}
    for c in conn.execute("SELECT * FROM competition WHERE archivee=0 ORDER BY id").fetchall():
        k = _identite(c)
        if k in vues and not c["distincte"] and (c["date"] or "") != (vues[k]["date"] or ""):
            out[c["id"]] = {"id": vues[k]["id"], "date": vues[k]["date"]}
        vues[k] = c
    return out


def marquer_distincte(conn, comp_id):
    n = conn.execute("UPDATE competition SET distincte=1 WHERE id=?", (comp_id,)).rowcount
    conn.commit()
    return bool(n)


def reporter_date(conn, nouvelle_id):
    """La nouvelle compétition est l'ancienne à une autre date : l'ancienne prend les
    informations et les tireurs du nouvel envoi, et garde ses liens et ses réponses."""
    ancienne = changements_de_date(conn).get(nouvelle_id)
    if ancienne is None:
        raise RepriseRefusee("Aucune compétition précédente à mettre à jour")
    if conn.execute(
            "SELECT 1 FROM confirmation cf WHERE cf.competition_id=? AND (cf.statut='confirmee' "
            "OR cf.lien_envoye_le IS NOT NULL OR EXISTS "
            "(SELECT 1 FROM relance r WHERE r.confirmation_id=cf.id))", (nouvelle_id,)).fetchone():
        raise RepriseRefusee("Des clubs ont déjà reçu le lien de la nouvelle date ou y ont "
                             "répondu : la mise à jour effacerait ces liens")
    anc_id = ancienne["id"]
    n = conn.execute("SELECT * FROM competition WHERE id=?", (nouvelle_id,)).fetchone()
    champs = ("nom", "genre", "date", "lieu", "date_limite", "arbitres_requis", "type_arbitrage",
              "seuil1", "seuil2", "source_arbitres")
    conn.execute(f"UPDATE competition SET {', '.join(f'{c}=?' for c in champs)}, "
                 "arme=IFNULL(?, arme), rappel=IFNULL(?, rappel) WHERE id=?",
                 (*[n[c] for c in champs], n["arme"], n["rappel"], anc_id))
    stats = {"qualifies_crees": 0, "qualifies_maj": 0, "confirmations_creees": 0}
    recus, genres = set(), set()
    for q in conn.execute("SELECT * FROM qualifie WHERE competition_id=? AND absent_import IS NULL",
                          (nouvelle_id,)).fetchall():
        qid = _upsert_qualifie(conn, anc_id, q["club_id"], dict(q), stats)
        if q["ajoute_par"]:  # ajouté à la main : le reste après le report
            conn.execute("UPDATE qualifie SET ajoute_par=?, ajoute_le=? WHERE id=?",
                         (q["ajoute_par"], q["ajoute_le"], qid))
        recus.add(qid)
        genres.add(q["genre"])
        _ensure_confirmation(conn, anc_id, q["club_id"], stats)
    if n["genre"] == "HD" or None in genres:
        genres = None
    absents = marquer_absents(conn, anc_id, recus, genres)
    conn.execute("DELETE FROM competition WHERE id=?", (nouvelle_id,))
    conn.commit()
    return {"competition_id": anc_id, "absents": absents, **stats}
