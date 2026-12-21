"""evenement.py — Regroupe l'individuel et les équipes d'un même événement.

Un club qualifié en individuel ET par équipes reçoit un seul mail avec ses
deux liens (Clément, 2026-12-21, option 1 : un mail, deux liens ; les pages
restent séparées). Rien à changer dans SelecGE : la plateforme reconnaît
elle-même les compétitions liées.

Deux compétitions sont liées pour un club quand :
  - le club a une confirmation dans chacune,
  - même catégorie et même arme, formats différents (individuel / equipe),
  - aucune n'est archivée,
  - dates de compétition à ECART_MAX_JOURS jours ou moins (indiv le samedi,
    équipes le dimanche par ex.).
"""
from archives import parse_date

ECART_MAX_JOURS = 3

FORMAT_LABEL = {"individuel": "Individuel", "equipe": "Équipes"}


def _norm(s):
    return (s or "").strip().lower()


def confirmations_liees(conn, confirmation_id, statut=None):
    """Autres confirmations du même club pour le même événement.

    Retourne une liste de dicts (id, token, competition_nom, format,
    date_limite, rappel, statut), triée individuel puis équipes.
    `statut` filtre les confirmations liées (ex. 'en_attente' pour les relances).
    """
    ref = conn.execute(
        "SELECT cf.club_id, co.id AS comp_id, co.categorie, co.arme, co.format, co.date "
        "FROM confirmation cf JOIN competition co ON co.id = cf.competition_id "
        "WHERE cf.id = ? AND co.archivee = 0",
        (confirmation_id,),
    ).fetchone()
    if ref is None:
        return []
    d_ref = parse_date(ref["date"])
    if d_ref is None:
        return []
    rows = conn.execute(
        "SELECT cf.id, cf.token, cf.statut, co.nom AS competition_nom, co.format, "
        "       co.categorie, co.arme, co.date, co.date_limite, co.rappel "
        "FROM confirmation cf JOIN competition co ON co.id = cf.competition_id "
        "WHERE cf.club_id = ? AND co.id != ? AND co.archivee = 0 AND co.format != ?",
        (ref["club_id"], ref["comp_id"], ref["format"]),
    ).fetchall()
    liees = []
    for r in rows:
        if _norm(r["categorie"]) != _norm(ref["categorie"]) or _norm(r["arme"]) != _norm(ref["arme"]):
            continue
        d = parse_date(r["date"])
        if d is None or abs((d - d_ref).days) > ECART_MAX_JOURS:
            continue
        if statut and r["statut"] != statut:
            continue
        liees.append({k: r[k] for k in ("id", "token", "competition_nom", "format",
                                        "date_limite", "rappel", "statut")})
    liees.sort(key=lambda x: (x["format"] != "individuel", x["competition_nom"]))
    return liees
