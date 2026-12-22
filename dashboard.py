"""dashboard.py — Agrégat secrétariat + export Excel (logique pure, testable)."""
import hmac
import io
import os

from flask import request

from arbitrage import NIVEAUX_LIBELLES

DEFAULT_ADMIN_TOKEN = "admin-local"  # accepté seulement sur le poste local


def admin_token():
    return os.environ.get("ADMIN_TOKEN", DEFAULT_ADMIN_TOKEN)


def is_admin(token):
    """Jeton des appels machine. Un jeton par défaut ou d'exemple, lisible sur GitHub,
    n'est jamais accepté sur le site en ligne."""
    attendu = admin_token()
    if attendu.startswith("CHANGEME"):
        return False
    if attendu == DEFAULT_ADMIN_TOKEN and request.host.split(":")[0] not in ("localhost", "127.0.0.1"):
        return False
    return hmac.compare_digest((token or "").encode(), attendu.encode())


def agreger(conn, archivees=False, saison=None):
    """Compétitions actives (par défaut) ou archivées, avec leur saison.

    saison='2026-2027' filtre sur une saison ; None = toutes.
    """
    from archives import saison_de
    from archives import parse_date
    from champs import champs_tireur
    from saisie import limite_depassee, version
    from clubs import adresses_envoi
    from ajouts import epreuves_open
    from reprise import changements_de_date
    reports = {} if archivees else changements_de_date(conn)
    competitions = conn.execute(
        "SELECT id, nom, categorie, format, arme, genre, date, lieu, date_limite, "
        "       archivee, date_archivage, rappel "
        "FROM competition WHERE archivee = ? ORDER BY date_limite, nom",
        (1 if archivees else 0,),
    ).fetchall()
    if saison:
        competitions = [c for c in competitions
                        if saison_de(c["date"], c["date_limite"]) == saison]
    out = []
    for comp in competitions:
        confs = conn.execute(
            "SELECT cf.id, cf.club_id, cf.token, cf.statut, cf.date_confirmation, "
            "       cf.confirme_par_email, cf.corrige_par, cf.date_correction, "
            "       cf.lien_envoye_le, cf.lien_envoye_par, "
            "       cf.mail_objet, cf.mail_le, cf.mail_erreur, "
            "       cl.nom AS club_nom, cl.email AS club_email, cl.email2 AS club_email2 "
            "FROM confirmation cf JOIN club cl ON cl.id = cf.club_id "
            "WHERE cf.competition_id = ? ORDER BY cl.nom",
            (comp["id"],),
        ).fetchall()
        clubs = []
        n_confirmes = n_presents = n_arbitres = 0
        for cf in confs:
            presents = conn.execute(
                "SELECT COUNT(*) AS n FROM participation_tireur "
                "WHERE confirmation_id = ? AND present = 1",
                (cf["id"],),
            ).fetchone()["n"]
            # Noms des arbitres déclarés, visibles au tableau de bord (Clément, 2026-12-19)
            liste_arbitres = [
                {"id": a["id"], "nom": a["nom"], "prenom": a["prenom"], "club": a["club"],
                 "niveau": a["niveau"],
                 "niveau_label": NIVEAUX_LIBELLES.get(a["niveau"], a["niveau"] or "")}
                for a in conn.execute(
                    "SELECT id, nom, prenom, club, niveau FROM arbitre "
                    "WHERE confirmation_id = ? ORDER BY nom, prenom",
                    (cf["id"],),
                ).fetchall()
            ]
            arbitres = len(liste_arbitres)
            tireurs = [
                {
                    "nom": t["nom"], "prenom": t["prenom"], "equipe": t["equipe"],
                    "present": t["present"], "taille_veste": t["taille_veste"],
                    "categorie_age": t["categorie_age"],
                }
                for t in conn.execute(
                    "SELECT q.nom, q.prenom, q.equipe, "
                    "       pt.present, pt.taille_veste, pt.categorie_age "
                    "FROM participation_tireur pt "
                    "LEFT JOIN qualifie q ON q.id = pt.qualifie_id "
                    "WHERE pt.confirmation_id = ? "
                    "ORDER BY q.equipe, q.rang, q.nom",
                    (cf["id"],),
                ).fetchall()
            ]
            attendus = [
                {"qualifie_id": q["id"], "nom": q["nom"], "prenom": q["prenom"],
                 "section": q["section"], "equipe": q["equipe"], "rang": q["rang"],
                 "genre": q["genre"], "rang_label": q["rang_label"],
                 "absent_import": q["absent_import"], "ajoute_par": q["ajoute_par"],
                 "ajoute_le": q["ajoute_le"]}
                for q in conn.execute(
                    "SELECT id, nom, prenom, section, equipe, rang, genre, rang_label, absent_import, "
                    "       ajoute_par, ajoute_le FROM qualifie "
                    "WHERE competition_id = ? AND club_id = ? ORDER BY equipe, rang, nom",
                    (comp["id"], cf["club_id"]),
                ).fetchall()
            ]
            saisie = {
                pt["qualifie_id"]: pt for pt in conn.execute(
                    "SELECT qualifie_id, present, taille_veste, categorie_age "
                    "FROM participation_tireur WHERE confirmation_id = ?",
                    (cf["id"],),
                ).fetchall()
            }
            roster = []
            for at in attendus:
                pt = saisie.get(at["qualifie_id"])
                roster.append({**at, "saisi": pt is not None,
                               "present": (pt["present"] if pt else None),
                               "taille_veste": (pt["taille_veste"] if pt else None),
                               "categorie_age": (pt["categorie_age"] if pt else None)})
            if cf["statut"] == "confirmee":
                n_confirmes += 1
            n_presents += presents
            n_arbitres += arbitres
            clubs.append({
                "club": cf["club_nom"], "email": cf["club_email"],
                "statut": cf["statut"], "date_confirmation": cf["date_confirmation"],
                "confirme_par_email": cf["confirme_par_email"],
                "corrige_par": cf["corrige_par"], "date_correction": cf["date_correction"],
                "presents": presents, "arbitres": arbitres,
                "liste_arbitres": liste_arbitres,
                "tireurs": tireurs, "attendus": roster,
                "attendus_total": len(attendus), "token": cf["token"],
                "confirmation_id": cf["id"], "version": version(cf),
                "email2": cf["club_email2"],
                "lien_envoye_le": cf["lien_envoye_le"],
                "lien_envoye_par": cf["lien_envoye_par"],
                "a_renseigner": not adresses_envoi(cf["club_email"], cf["club_email2"]),
                "mail_objet": cf["mail_objet"], "mail_le": cf["mail_le"],
                "mail_erreur": cf["mail_erreur"],
            })
        total = len(confs)
        out.append({
            "id": comp["id"], "nom": comp["nom"], "categorie": comp["categorie"],
            "format": comp["format"], "arme": comp["arme"], "genre": comp["genre"],
            "date": comp["date"], "lieu": comp["lieu"],
            "date_limite": comp["date_limite"], "clubs_total": total,
            "archivee": bool(comp["archivee"]), "date_archivage": comp["date_archivage"],
            "rappel": comp["rappel"] or "",
            "epreuves_open": epreuves_open(conn, comp) if comp["format"] == "individuel" else [],
            "date_limite_illisible": parse_date(comp["date_limite"]) is None,
            "close": limite_depassee(comp["date_limite"]),
            "ancienne_date": reports.get(comp["id"]),
            "saison": saison_de(comp["date"], comp["date_limite"]),
            "champs": champs_tireur(comp["categorie"], comp["nom"]),
            "clubs_confirmes": n_confirmes, "clubs_en_attente": total - n_confirmes,
            "tireurs_presents": n_presents, "arbitres": n_arbitres, "clubs": clubs,
        })
    return out


def participations_export(conn, competition_id):
    tireurs = conn.execute(
        # Tous les qualifiés des clubs ayant confirmé, y compris « Sans réponse »
        "SELECT cl.nom AS club, q.equipe, q.section, q.nom, q.prenom, "
        "       pt.present, pt.taille_veste, pt.categorie_age "
        "FROM qualifie q "
        "JOIN confirmation cf ON cf.competition_id = q.competition_id AND cf.club_id = q.club_id "
        "JOIN club cl ON cl.id = cf.club_id "
        "LEFT JOIN participation_tireur pt ON pt.qualifie_id = q.id AND pt.confirmation_id = cf.id "
        "WHERE cf.competition_id = ? AND cf.statut = 'confirmee' "
        "ORDER BY cl.nom, q.equipe, q.rang",
        (competition_id,),
    ).fetchall()
    arbitres = conn.execute(
        "SELECT cl.nom AS club_confirmant, a.nom, a.prenom, a.club, a.niveau "
        "FROM arbitre a "
        "JOIN confirmation cf ON cf.id = a.confirmation_id "
        "JOIN club cl ON cl.id = cf.club_id "
        # Même d'un club encore en attente : le secrétariat a pu l'ajouter
        "WHERE cf.competition_id = ? "
        "ORDER BY cl.nom, a.nom",
        (competition_id,),
    ).fetchall()
    return tireurs, arbitres


def construire_xlsx(comp_nom, tireurs, arbitres):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from classeur import ajouter_ligne
    wb = Workbook()
    gras = Font(bold=True)
    ws = wb.active
    ws.title = "Tireurs"
    entetes_t = ["Club", "Équipe", "Section", "Nom", "Prénom",
                 "Participation", "Veste", "Catégorie d'âge"]
    ajouter_ligne(ws, entetes_t)
    for c in ws[1]:
        c.font = gras
    for t in tireurs:
        ajouter_ligne(ws, [
            t["club"], t["equipe"], t["section"], t["nom"], t["prenom"],
            "Sans réponse" if t["present"] is None else ("Confirmé" if t["present"] else "Désisté"),
            t["taille_veste"] or "", t["categorie_age"] or "",
        ])
    wa = wb.create_sheet("Arbitres")
    entetes_a = ["Club confirmant", "Nom", "Prénom", "Club arbitre", "Niveau"]
    ajouter_ligne(wa, entetes_a)
    for c in wa[1]:
        c.font = gras
    for a in arbitres:
        ajouter_ligne(wa, [a["club_confirmant"], a["nom"], a["prenom"], a["club"], a["niveau"]])
    for sheet, entetes in ((ws, entetes_t), (wa, entetes_a)):
        for i, _ in enumerate(entetes, start=1):
            sheet.column_dimensions[chr(64 + i)].width = 20
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
