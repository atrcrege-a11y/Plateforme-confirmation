"""routes/dashboard.py — Vue secrétariat (3.1), protégée par session.

Accès humain : connexion (auth.login_requis / api_auth). Rôles admin et
secrétariat voient le dashboard et l'export. Le déclencheur cron garde son
token (appel machine, pas d'humain).
"""

from flask import Blueprint, jsonify, abort, render_template, Response, request

from db import get_connection
from champs import champs_tireur
import dashboard as dash
import ajouts
import archives
import auth
import reprise
from saisie import SaisieInvalide, limite_depassee, valider, version

from horloge import horodatage

bp = Blueprint("dashboard", __name__)

VUE = ("admin", "secretariat")  # rôles autorisés à consulter le dashboard


@bp.route("/dashboard", methods=["GET"])
@auth.login_requis
def page_dashboard():
    return render_template("dashboard.html", user=auth.utilisateur_courant())


@bp.route("/api/dashboard", methods=["GET"])
@auth.api_auth(*VUE)
def api_dashboard():
    conn = get_connection()
    try:
        archivees = request.args.get("archivees") == "1"
        saison = request.args.get("saison") or None  # absent = toutes
        return jsonify({
            "competitions": dash.agreger(conn, archivees=archivees, saison=saison),
            "saison_courante": archives.saison_courante(),
            "saisons": archives.saisons_disponibles(conn, archivees=archivees),
        })
    finally:
        conn.close()


@bp.route("/api/dashboard/export/<int:comp_id>", methods=["GET"])
@auth.api_auth(*VUE)
def export_xlsx(comp_id):
    conn = get_connection()
    try:
        comp = conn.execute(
            "SELECT nom FROM competition WHERE id = ?", (comp_id,)
        ).fetchone()
        if comp is None:
            abort(404, description="Compétition inconnue")
        tireurs, arbitres = dash.participations_export(conn, comp_id)
        contenu = dash.construire_xlsx(comp["nom"], tireurs, arbitres)
    finally:
        conn.close()
    fichier = f"participations_comp{comp_id}.xlsx"
    return Response(
        contenu,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fichier}"'},
    )


@bp.route("/api/dashboard/corriger/<int:confirmation_id>", methods=["POST"])
@auth.api_auth(*VUE)
def corriger_confirmation(confirmation_id):
    """Correction manuelle d'un club par le secrétariat (outrepasse le lien magique).

    Trace `corrige_par`/`date_correction` SANS toucher `confirme_par_email`
    (distinct d'une confirmation spontanee du club).
    """
    data = request.get_json(silent=True) or {}
    participations = data.get("participations", [])
    # Clé « arbitres » absente → on garde les arbitres déclarés par le club
    # (avant le 2026-12-19, « ✎ Modifier » envoyait [] et les effaçait).
    remplacer_arbitres = "arbitres" in data
    arbitres = data.get("arbitres") or []
    user = auth.utilisateur_courant()
    conn = get_connection()
    try:
        conf = conn.execute(
            "SELECT * FROM confirmation WHERE id = ?", (confirmation_id,)
        ).fetchone()
        if conf is None:
            abort(404, description="Confirmation inconnue")
        comp_id, club_id = conf["competition_id"], conf["club_id"]
        comp = conn.execute(
            "SELECT categorie, nom, archivee FROM competition WHERE id = ?", (comp_id,)
        ).fetchone()
        if comp["archivee"]:
            return jsonify({"error": "Compétition archivée : restaurez-la pour la corriger"}), 409

        if "version" in data and data["version"] != version(conf):
            return jsonify({"error": "Le club a répondu depuis l'affichage de cette page : "
                                     "actualisez avant de corriger"}), 409
        try:
            participations, arbitres = valider(participations, arbitres)
        except SaisieInvalide as e:
            abort(400, description=str(e))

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
            hors = [i for i in ids if i not in autorises]
            if hors:
                abort(403, description=f"Tireur(s) hors de ce club : {hors}")

        requis = [c["key"] for c in champs_tireur(comp["categorie"], comp["nom"]) if c.get("required")]
        for p in participations:
            if p.get("present"):
                for key in requis:
                    if not (p.get(key) or "").strip():
                        abort(400, description=f"Veste manquante pour un tireur confirmé" if key == "taille_veste"
                              else f"Champ '{key}' manquant pour un tireur confirmé")

        conn.execute("DELETE FROM participation_tireur WHERE confirmation_id = ?", (confirmation_id,))
        if remplacer_arbitres:
            conn.execute("DELETE FROM arbitre WHERE confirmation_id = ?", (confirmation_id,))
        for p in participations:
            conn.execute(
                "INSERT INTO participation_tireur"
                "(confirmation_id, qualifie_id, present, taille_veste, categorie_age)"
                " VALUES (?,?,?,?,?)",
                (confirmation_id, p.get("qualifie_id"),
                 1 if p.get("present") else 0,
                 p.get("taille_veste"), p.get("categorie_age")),
            )
        for a in arbitres:
            conn.execute(
                "INSERT INTO arbitre(confirmation_id, nom, prenom, club, niveau)"
                " VALUES (?,?,?,?,?)",
                (confirmation_id, a.get("nom"), a.get("prenom"), a.get("club"), a.get("niveau")),
            )
        # Tous les tireurs en « Sans réponse » → la confirmation repasse en attente (Clément, 2026-12-18)
        statut = "confirmee" if participations else "en_attente"
        conn.execute(
            "UPDATE confirmation SET statut=?, corrige_par=?, date_correction=?"
            " WHERE id=?",
            (statut, user["email"], horodatage(),
             confirmation_id),
        )
        conn.commit()
        return jsonify({
            "statut": statut,
            "corrige_par": user["email"],
            "tireurs_enregistres": len(participations),
            "arbitres_enregistres": len(arbitres) if remplacer_arbitres else conn.execute(
                "SELECT COUNT(*) FROM arbitre WHERE confirmation_id = ?", (confirmation_id,)
            ).fetchone()[0],
        }), 200
    finally:
        conn.close()


@bp.route("/api/dashboard/envoyer-lien/<int:confirmation_id>", methods=["POST"])
@auth.api_auth(*VUE)
def envoyer_lien(confirmation_id):
    """Envoie au club son lien de confirmation (mail principal + secondaire).

    Rien n'est envoyé automatiquement : l'envoi se fait club par club, à la
    demande du secrétariat (Clément, 2026-12-19). La date du dernier envoi
    réussi est gardée pour l'affichage.
    """
    from clubs import adresses_envoi
    from rappels import base_url
    from mailer import noter_envoi, notifier_invitation_club
    from evenement import confirmations_liees
    conn = get_connection()
    try:
        r = conn.execute(
            "SELECT cf.token, cl.nom AS club_nom, cl.email, cl.email2, "
            "       co.nom AS comp_nom, co.date_limite, co.rappel, co.archivee, co.format "
            "FROM confirmation cf JOIN club cl ON cl.id = cf.club_id "
            "JOIN competition co ON co.id = cf.competition_id WHERE cf.id = ?",
            (confirmation_id,),
        ).fetchone()
        if r is None:
            abort(404, description="Confirmation inconnue")
        if r["archivee"]:
            return jsonify({"error": "Compétition archivée : restaurez-la pour envoyer le lien"}), 409
        adresses = adresses_envoi(r["email"], r["email2"])
        if not adresses:  # vide ou provisoire : le club ne recevrait rien
            return jsonify({"error": "Adresse du club à renseigner dans la page Clubs"}), 400
        # Indiv + équipes du même événement : un seul mail, un seul lien (la
        # page regroupe les deux), lien de l'individuel en priorité.
        moi = {"id": confirmation_id, "token": r["token"], "competition_nom": r["comp_nom"],
               "format": r["format"], "date_limite": r["date_limite"], "rappel": r["rappel"]}
        groupe = sorted([moi] + confirmations_liees(conn, confirmation_id),
                        key=lambda x: x["format"] != "individuel")
        if all(limite_depassee(g["date_limite"]) for g in groupe):
            return jsonify({"error": "Date limite dépassée : le club ne peut plus répondre"}), 409
        tete, autres = groupe[0], groupe[1:]
        lien = f"{base_url()}/c/{tete['token']}"
        res = notifier_invitation_club(adresses, r["club_nom"], tete["competition_nom"],
                                       tete["date_limite"], lien, rappel=tete["rappel"],
                                       autres=autres)
        noter_envoi(conn, [g["id"] for g in groupe], "Lien", ("club", res))
        if not res["sent"] and not res["dry_run"]:
            return jsonify({"error": f"Échec de l'envoi : {res['error']}",
                            "destinataires": adresses}), 502
        if res["dry_run"]:  # SMTP non configuré (local/tests) : rien n'est parti
            return jsonify({"sent": False, "dry_run": True, "destinataires": adresses})
        quand = horodatage()
        par = auth.utilisateur_courant()["email"]
        ids = [g["id"] for g in groupe]
        conn.executemany("UPDATE confirmation SET lien_envoye_le=?, lien_envoye_par=? WHERE id=?",
                         [(quand, par, i) for i in ids])
        conn.commit()
        return jsonify({"sent": True, "dry_run": False,
                        "destinataires": adresses, "lien_envoye_le": quand,
                        "lien_envoye_par": par, "confirmations": ids})
    finally:
        conn.close()


@bp.route("/api/dashboard/tireurs/<int:comp_id>", methods=["POST"])
@auth.api_auth(*VUE)
def ajouter_tireur(comp_id):
    """Tireur hors sélection, ajouté à la demande d'un club (épreuves open)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, description="Demande incomplète")
    conn = get_connection()
    try:
        return jsonify(ajouts.ajouter(conn, comp_id, data, auth.utilisateur_courant()["email"])), 201
    except ajouts.AjoutRefuse as e:
        return jsonify({"error": str(e), "a_confirmer": e.a_confirmer}), e.code
    finally:
        conn.close()


@bp.route("/api/dashboard/arbitres/<int:confirmation_id>", methods=["POST"])
@auth.api_auth(*VUE)
def ajouter_arbitre(confirmation_id):
    """Arbitre ajouté en dépannage pour un club (sinon le club le saisit par son lien)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, description="Demande incomplète")
    conn = get_connection()
    try:
        return jsonify(ajouts.ajouter_arbitre(
            conn, confirmation_id, data, auth.utilisateur_courant()["email"])), 201
    except ajouts.AjoutRefuse as e:
        return jsonify({"error": str(e), "a_confirmer": e.a_confirmer}), e.code
    finally:
        conn.close()


@bp.route("/api/dashboard/arbitres/<int:arbitre_id>/retirer", methods=["POST"])
@auth.api_auth(*VUE)
def retirer_arbitre(arbitre_id):
    conn = get_connection()
    try:
        return jsonify(ajouts.retirer_arbitre(conn, arbitre_id, auth.utilisateur_courant()["email"]))
    except ajouts.AjoutRefuse as e:
        return jsonify({"error": str(e)}), e.code
    finally:
        conn.close()


# ── Écarts avec le dernier envoi SelecGE ──────────────────────────

@bp.route("/api/dashboard/absents/<int:comp_id>", methods=["POST"])
@auth.api_auth(*VUE)
def traiter_absents(comp_id):
    """Tireurs absents du dernier envoi : action « retirer » ou « garder »."""
    data = request.get_json(silent=True) or {}
    ids, action = data.get("ids"), data.get("action")
    if not isinstance(ids, list) or action not in ("retirer", "garder"):
        abort(400, description="Demande incomplète")
    conn = get_connection()
    try:
        return jsonify({"traites": getattr(reprise, action)(conn, comp_id, ids)})
    finally:
        conn.close()


@bp.route("/api/dashboard/changement-date/<int:comp_id>", methods=["POST"])
@auth.api_auth(*VUE)
def changement_date(comp_id):
    """meme=true : même compétition reportée ; meme=false : compétition différente."""
    meme = (request.get_json(silent=True) or {}).get("meme")
    if not isinstance(meme, bool):
        abort(400, description="Demande incomplète")
    conn = get_connection()
    try:
        if meme:
            return jsonify(reprise.reporter_date(conn, comp_id))
        if not reprise.marquer_distincte(conn, comp_id):
            abort(404, description="Compétition introuvable")
        return jsonify({"distincte": True})
    except reprise.RepriseRefusee as e:
        return jsonify({"error": str(e)}), 409
    finally:
        conn.close()


# ── Archivage / purge ─────────────────────────────────────────────

@bp.route("/api/dashboard/rappel/<int:comp_id>", methods=["POST"])
@auth.api_auth(*VUE)
def enregistrer_rappel(comp_id):
    """Rappel quotas et critères (texte libre) affiché aux clubs : page et mails."""
    texte = ((request.get_json(silent=True) or {}).get("rappel") or "").strip()
    if len(texte) > 4000:
        abort(400, description="Rappel trop long (4000 caractères maximum)")
    conn = get_connection()
    try:
        n = conn.execute("UPDATE competition SET rappel=? WHERE id=?",
                         (texte or None, comp_id)).rowcount
        if not n:
            abort(404, description="Compétition introuvable")
        conn.commit()
        return jsonify({"ok": True, "rappel": texte})
    finally:
        conn.close()


@bp.route("/api/dashboard/archiver/<int:comp_id>", methods=["POST"])
@auth.api_auth(*VUE)
def archiver(comp_id):
    conn = get_connection()
    try:
        if not archives.archiver(conn, comp_id):
            return jsonify({"error": "Compétition inconnue ou déjà archivée"}), 404
        return jsonify({"archivee": True})
    finally:
        conn.close()


@bp.route("/api/dashboard/restaurer/<int:comp_id>", methods=["POST"])
@auth.api_auth(*VUE)
def restaurer(comp_id):
    conn = get_connection()
    try:
        if not archives.restaurer(conn, comp_id):
            return jsonify({"error": "Compétition inconnue ou non archivée"}), 404
        return jsonify({"archivee": False})
    finally:
        conn.close()


@bp.route("/api/dashboard/archiver-terminees", methods=["POST"])
@auth.api_auth(*VUE)
def archiver_terminees():
    conn = get_connection()
    try:
        return jsonify({"archivees": archives.archiver_terminees(conn)})
    finally:
        conn.close()


@bp.route("/api/dashboard/saisons", methods=["GET"])
@auth.api_auth(*VUE)
def saisons():
    conn = get_connection()
    try:
        return jsonify({"saisons": archives.saisons_archivees(conn)})
    finally:
        conn.close()


@bp.route("/api/dashboard/export-saison/<saison>", methods=["GET"])
@auth.api_auth(*VUE)
def export_saison(saison):
    conn = get_connection()
    try:
        contenu = archives.export_saison(conn, saison, auth.utilisateur_courant()["email"])
    finally:
        conn.close()
    if contenu is None:
        abort(404, description="Aucune compétition archivée pour cette saison")
    return Response(
        contenu,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":
                 f'attachment; filename="archives_{saison.replace(" ", "_")}.xlsx"'},
    )


@bp.route("/api/dashboard/purger", methods=["POST"])
@auth.api_auth("admin")
def purger():
    """Suppression définitive d'une saison archivée (admin, après export)."""
    data = request.get_json(silent=True) or {}
    saison = data.get("saison") or ""
    if data.get("confirmation") != saison:
        return jsonify({"error": "Confirmation incorrecte : retapez le nom de la saison"}), 400
    conn = get_connection()
    try:
        n = archives.purger_saison(conn, saison, auth.utilisateur_courant()["email"])
    except archives.PurgeRefusee as e:
        return jsonify({"error": str(e)}), 409
    finally:
        conn.close()
    return jsonify({"saison": saison, "competitions_supprimees": n})


@bp.route("/cron/rappels/<token>", methods=["GET"])
def cron_rappels(token):
    """Déclencheur HTTP des rappels (cron externe). Protégé par le token admin."""
    if not dash.is_admin(token):
        abort(404)
    from rappels import envoyer_rappels
    conn = get_connection()
    try:
        res = envoyer_rappels(conn)
    finally:
        conn.close()
    return jsonify({
        "envois": len(res),
        "details": [
            {"club": r["club_nom"], "competition": r["competition_nom"],
             "jours_restants": r["jours_restants"], "sent": r["sent"],
             "dry_run": r["dry_run"], "error": r["error"]}
            for r in res
        ],
    })
