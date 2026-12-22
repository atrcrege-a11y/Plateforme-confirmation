"""app.py — Fabrique Flask de la plateforme de confirmation.

Auth par session (cookie). SECRET_KEY via env (obligatoire en prod).
"""
import os
import secrets

from flask import Flask, jsonify, redirect, request, url_for
from werkzeug.exceptions import HTTPException

from routes.confirm import bp as bp_confirm
from routes.dashboard import bp as bp_dashboard
from routes.auth import bp as bp_auth
from routes.import_api import bp as bp_import
from routes.clubs import bp as bp_clubs
from routes.sauvegarde import bp as bp_sauvegarde


def create_app():
    app = Flask(__name__)
    # Sans clé réelle, une clé au hasard : les sessions sautent au redémarrage, mais
    # personne ne peut en fabriquer une avec une valeur lue sur GitHub.
    cle = os.environ.get("SECRET_KEY", "")
    app.secret_key = cle if cle and not cle.startswith("CHANGEME") else secrets.token_hex(32)
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # En prod HTTPS (PythonAnywhere) : cookie envoyé seulement en HTTPS.
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    )

    @app.route("/")
    def accueil():
        return redirect(url_for("dashboard.page_dashboard"))

    @app.route("/health")
    def health():
        return jsonify({"status": "ok", "service": "confirmation-lrege"})

    @app.errorhandler(HTTPException)
    def erreur_http(e):
        """Erreurs des API en JSON {"error": message} : le front affiche le motif
        (ex. « Champ 'taille_veste' manquant ») au lieu du seul code HTTP."""
        if request.path.startswith("/api/"):
            return jsonify({"error": e.description}), e.code
        return e

    app.register_blueprint(bp_auth)
    app.register_blueprint(bp_confirm)
    app.register_blueprint(bp_dashboard)
    app.register_blueprint(bp_import)
    app.register_blueprint(bp_clubs)
    app.register_blueprint(bp_sauvegarde)
    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5002, debug=True)
