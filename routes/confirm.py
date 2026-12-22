"""routes/confirm.py — Lecture + enregistrement des confirmations (2.2)."""

from flask import Blueprint, jsonify, request, abort, render_template

from db import get_connection
from arbitrage import calculer_arbitres_requis
from champs import champs_tireur
from mailer import notifier_confirmation, notifier_accuse_club, noter_envoi
from evenement import confirmations_liees
from saisie import SaisieInvalide, limite_depassee, valider, version
from horloge import horodatage

bp = Blueprint("confirm", __name__)


def _row(conn, sql, args=()):
    return conn.execute(sql, args).fetchone()


def _confirmation(conn, token):
    return _row(conn, "SELECT * FROM confirmation WHERE token = ?", (token,))


@bp.route("/c/<token>", methods=["GET"])
def page_confirmation(token):
    return render_template("confirmation.html", token=token)


@bp.route("/api/c/<token>", methods=["GET"])
def lire_confirmation(token):
    conn = get_connection()
    try:
        conf = _confirmation(conn, token)
        if conf is None:
            abort(404, description="Lien invalide ou expiré")
        comp = _row(conn, "SELECT * FROM competition WHERE id = ?", (conf["competition_id"],))
        club = _row(conn, "SELECT * FROM club WHERE id = ?", (conf["club_id"],))
        qualifies = conn.execute(
            "SELECT q.id, q.club_id, q.nom, q.prenom, q.section, q.equipe, q.rang, q.rang_label, q.genre, "
            "       c.nom AS club_nom "
            "FROM qualifie q JOIN club c ON c.id = q.club_id "
            "WHERE q.competition_id = ? ORDER BY q.id",
            (conf["competition_id"],),
        ).fetchall()
        partic = {
            r["qualifie_id"]: dict(r)
            for r in conn.execute(
                "SELECT qualifie_id, present, taille_veste, categorie_age "
                "FROM participation_tireur WHERE confirmation_id = ?",
                (conf["id"],),
            ).fetchall()
        }
        # Réponses des autres clubs (statut seul, choix Clément 2026-12-18)
        autres = {
            r["qualifie_id"]: r["present"]
            for r in conn.execute(
                "SELECT pt.qualifie_id, pt.present FROM participation_tireur pt "
                "JOIN confirmation cf ON cf.id = pt.confirmation_id "
                "WHERE cf.competition_id = ? AND cf.id <> ?",
                (conf["competition_id"], conf["id"]),
            ).fetchall()
        }
        arbitres = [dict(r) for r in conn.execute(
            "SELECT nom, prenom, club, niveau FROM arbitre WHERE confirmation_id = ?",
            (conf["id"],),
        ).fetchall()]
        mine_count = sum(1 for q in qualifies if q["club_id"] == conf["club_id"])
        return jsonify({
            "competition": {
                "id": comp["id"], "nom": comp["nom"], "categorie": comp["categorie"],
                "format": comp["format"], "arme": comp["arme"], "genre": comp["genre"],
                "date": comp["date"], "lieu": comp["lieu"], "date_limite": comp["date_limite"],
                "champs": champs_tireur(comp["categorie"], comp["nom"]),
                "rappel": comp["rappel"] or "",
            },
            "club": {"id": club["id"], "nom": club["nom"]},
            "statut": conf["statut"],
            "archivee": bool(comp["archivee"]),
            "close": limite_depassee(comp["date_limite"]),
            "version": version(conf),
            "arbitrage": {
                "arbitres_requis": bool(comp["arbitres_requis"]),
                "type_arbitrage": comp["type_arbitrage"],
                "source": comp["source_arbitres"],
                "seuil1": comp["seuil1"], "seuil2": comp["seuil2"],
                "arbitres_requis_nombre": calculer_arbitres_requis(
                    mine_count, comp["type_arbitrage"], comp["seuil1"], comp["seuil2"]),
            },
            "qualifies": [{
                "id": q["id"], "nom": q["nom"], "prenom": q["prenom"],
                "section": q["section"], "equipe": q["equipe"], "rang": q["rang"],
                "rang_label": q["rang_label"], "genre": q["genre"], "club": q["club_nom"],
                "mine": q["club_id"] == conf["club_id"],
                "saisie": partic.get(q["id"]),
                "statut_autre": (None if q["club_id"] == conf["club_id"]
                                 else {1: "confirme", 0: "desiste"}.get(autres.get(q["id"]), "sans_reponse")),
            } for q in qualifies],
            "arbitres": arbitres,
            # Même événement en individuel + équipes : la page les affiche ensemble
            "liees": [{"token": l["token"], "competition_nom": l["competition_nom"],
                       "format": l["format"]}
                      for l in confirmations_liees(conn, conf["id"])],
        })
    finally:
        conn.close()


@bp.route("/api/confirm/<token>", methods=["POST"])
def enregistrer_confirmation(token):
    data = request.get_json(silent=True) or {}
    participations = data.get("participations", [])
    arbitres = data.get("arbitres", [])
    conn = get_connection()
    try:
        conf = _confirmation(conn, token)
        if conf is None:
            abort(404, description="Lien invalide ou expiré")
        # Modification = le club re-soumet une sélection DÉJÀ confirmée.
        est_modification = conf["statut"] == "confirmee"
        comp_id, club_id = conf["competition_id"], conf["club_id"]
        comp = _row(conn, "SELECT categorie, nom, archivee, rappel, date_limite FROM competition WHERE id = ?", (comp_id,))
        if comp["archivee"]:
            abort(409, description="Compétition archivée : confirmation close")
        if limite_depassee(comp["date_limite"]):
            abort(409, description="La date limite est dépassée : les réponses sont closes. "
                                   "Contactez le secrétariat de la Ligue.")
        if "version" in data and data["version"] != version(conf):
            abort(409, description="Vos réponses ont été modifiées depuis l'ouverture de cette "
                                   "page. Rechargez-la avant de valider.")
        try:
            participations, arbitres = valider(participations, arbitres)
        except SaisieInvalide as e:
            abort(400, description=str(e))
        if not participations:
            abort(400, description="Choisis « Confirmé » ou « Désisté » pour au moins un tireur.")
        club = _row(conn, "SELECT nom, email, email2 FROM club WHERE id = ?", (club_id,))

        ids = [p.get("qualifie_id") for p in participations]
        if ids:
            placeholders = ",".join("?" * len(ids))
            autorises = {
                r["id"] for r in conn.execute(
                    f"SELECT id FROM qualifie WHERE id IN ({placeholders}) "
                    f"AND competition_id = ? AND club_id = ?",
                    (*ids, comp_id, club_id),
                ).fetchall()
            }
            hors_perimetre = [i for i in ids if i not in autorises]
            if hors_perimetre:
                abort(403, description=f"Tireur(s) hors de votre périmètre : {hors_perimetre}")

        requis = [c["key"] for c in champs_tireur(comp["categorie"], comp["nom"]) if c.get("required")]
        for p in participations:
            if p.get("present"):
                for key in requis:
                    if not (p.get(key) or "").strip():
                        abort(400, description=f"Champ '{key}' manquant pour un tireur confirmé")

        conn.execute("DELETE FROM participation_tireur WHERE confirmation_id = ?", (conf["id"],))
        conn.execute("DELETE FROM arbitre WHERE confirmation_id = ?", (conf["id"],))
        for p in participations:
            conn.execute(
                "INSERT INTO participation_tireur"
                "(confirmation_id, qualifie_id, present, taille_veste, categorie_age)"
                " VALUES (?,?,?,?,?)",
                (conf["id"], p.get("qualifie_id"),
                 1 if p.get("present") else 0,
                 p.get("taille_veste"), p.get("categorie_age")),
            )
        for a in arbitres:
            conn.execute(
                "INSERT INTO arbitre(confirmation_id, nom, prenom, club, niveau)"
                " VALUES (?,?,?,?,?)",
                (conf["id"], a.get("nom"), a.get("prenom"), a.get("club"), a.get("niveau")),
            )
        conn.execute(
            "UPDATE confirmation SET statut='confirmee', date_confirmation=?, confirme_par_email=?"
            " WHERE id=?",
            (horodatage(),
             data.get("confirme_par_email"), conf["id"]),
        )
        conn.commit()

        tireurs_detail = [
            {
                "nom": r["nom"], "prenom": r["prenom"],
                "present": None if r["present"] is None else bool(r["present"]),
                "taille_veste": r["taille_veste"], "categorie_age": r["categorie_age"],
                "equipe": r["equipe"], "section": r["section"], "genre": r["genre"],
            }
            for r in conn.execute(
                # Tous les tireurs du club : sans ligne de participation = « Sans réponse »
                "SELECT q.nom, q.prenom, q.equipe, q.section, q.genre, pt.present, pt.taille_veste, pt.categorie_age "
                "FROM qualifie q "
                "LEFT JOIN participation_tireur pt "
                "  ON pt.qualifie_id = q.id AND pt.confirmation_id = ? "
                "WHERE q.competition_id = ? AND q.club_id = ? ORDER BY q.equipe, q.rang, q.nom",
                (conf["id"], comp_id, club_id),
            ).fetchall()
        ]
        arbitres_detail = [
            {"nom": a.get("nom"), "prenom": a.get("prenom"),
             "club": a.get("club"), "niveau": a.get("niveau")}
            for a in arbitres
        ]
        notif = notifier_confirmation(comp["nom"], club["nom"], tireurs_detail,
                                      arbitres_detail, modification=est_modification)
        # Accusé détaillé au club (best-effort, n'altère pas la confirmation)
        from rappels import base_url
        from clubs import adresses_envoi
        accuse = notifier_accuse_club(comp["nom"], club["nom"], adresses_envoi(club["email"], club["email2"]),
                                      tireurs_detail, arbitres_detail,
                                      lien=f"{base_url()}/c/{token}", rappel=comp["rappel"],
                                      modification=est_modification)
        noter_envoi(conn, [conf["id"]], "Récapitulatif",
                    ("club", accuse), ("secrétariat", notif))

        return jsonify({
            "statut": "confirmee",
            "modification": est_modification,
            "version": version(_confirmation(conn, token)),
            "tireurs_enregistres": len(participations),
            "arbitres_enregistres": len(arbitres),
            # Détail pour l'écran de fin côté club (Clément, 2026-12-19)
            "tireurs": tireurs_detail,
            "arbitres": arbitres_detail,
            "date_limite": comp["date_limite"],
            "notification": {"dry_run": notif["dry_run"], "sent": notif["sent"]},
            "accuse_club": {"dry_run": accuse["dry_run"], "sent": accuse["sent"],
                            "recipients": accuse["recipients"]},
        }), 201
    finally:
        conn.close()
