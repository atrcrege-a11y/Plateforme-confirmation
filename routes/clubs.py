"""routes/clubs.py — Page « Clubs » : adresses des clubs, export/import Excel."""

from flask import Blueprint, jsonify, render_template, Response, request, abort

from db import get_connection
import auth
import clubs

from horloge import aujourdhui

bp = Blueprint("clubs", __name__)

VUE = ("admin", "secretariat")
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@bp.route("/clubs", methods=["GET"])
@auth.login_requis
def page_clubs():
    return render_template("clubs.html", user=auth.utilisateur_courant())


@bp.route("/api/clubs", methods=["GET"])
@auth.api_auth(*VUE)
def api_lister():
    conn = get_connection()
    try:
        return jsonify({"clubs": clubs.lister(conn)})
    finally:
        conn.close()


@bp.route("/api/clubs/<int:club_id>", methods=["PUT"])
@auth.api_auth(*VUE)
def api_modifier(club_id):
    d = request.get_json(silent=True) or {}
    conn = get_connection()
    try:
        err = clubs.modifier(conn, club_id, d.get("correspondant"), d.get("email"),
                             d.get("email2"), nom=d.get("nom"))
        if err:
            abort(404 if err == ["club introuvable"] else 400, description=" ; ".join(err))
        return jsonify({"ok": True})
    finally:
        conn.close()


@bp.route("/api/clubs", methods=["POST"])
@auth.api_auth(*VUE)
def api_ajouter():
    d = request.get_json(silent=True) or {}
    conn = get_connection()
    try:
        cid, err = clubs.ajouter(conn, d.get("nom"), d.get("correspondant"), d.get("email"),
                                 d.get("email2"))
        if err:
            abort(400, description=" ; ".join(err))
        return jsonify({"ok": True, "id": cid}), 201
    finally:
        conn.close()


@bp.route("/api/clubs/<int:club_id>/armes", methods=["PUT"])
@auth.api_auth(*VUE)
def api_armes(club_id):
    armes = (request.get_json(silent=True) or {}).get("armes") or []
    conn = get_connection()
    try:
        if not conn.execute("SELECT 1 FROM club WHERE id=?", (club_id,)).fetchone():
            abort(404, description="club introuvable")
        clubs.definir_armes(conn, club_id, [a for a in armes if isinstance(a, str)])
        return jsonify({"ok": True})
    finally:
        conn.close()


@bp.route("/api/clubs/<int:club_id>", methods=["DELETE"])
@auth.api_auth(*VUE)
def api_supprimer(club_id):
    conn = get_connection()
    try:
        err = clubs.supprimer(conn, club_id)
        if err:
            abort(404 if err == ["club introuvable"] else 409, description=" ; ".join(err))
        return jsonify({"ok": True})
    finally:
        conn.close()


@bp.route("/api/clubs/export", methods=["GET"])
@auth.api_auth(*VUE)
def api_export():
    conn = get_connection()
    try:
        data = clubs.exporter_xlsx(conn)
    finally:
        conn.close()
    nom = f"clubs_{aujourdhui().isoformat()}.xlsx"
    return Response(data, mimetype=_XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{nom}"'})


@bp.route("/api/clubs/import", methods=["POST"])
@auth.api_auth(*VUE)
def api_import():
    """mode=apercu (défaut) : ne modifie rien. mode=appliquer : écrit ajouts + modifications."""
    f = request.files.get("fichier")
    if f is None or not f.filename:
        abort(400, description="Aucun fichier reçu")
    lignes, erreurs = clubs.lire_fichier(f.read(), f.filename)
    if erreurs:
        abort(400, description=" ".join(erreurs))
    conn = get_connection()
    try:
        if request.form.get("mode") == "appliquer":
            res = clubs.appliquer(conn, lignes)
            return jsonify({**res, "applique": True})
        return jsonify({**clubs.apercu(conn, lignes), "applique": False})
    finally:
        conn.close()
