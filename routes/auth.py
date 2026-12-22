"""routes/auth.py — Connexion / déconnexion / mot de passe (session cookie)."""
import re

from flask import Blueprint, render_template, request, redirect, url_for, session

from db import get_connection
import auth

bp = Blueprint("auth", __name__)

BLOQUE = "Trop d'essais. Réessayez dans 15 minutes."
MDP_MIN = 10


def _page_interne(url):
    """Seule une page du site est acceptée après connexion (pas « //autre-site »)."""
    return bool(re.match(r"^/(?![/\\])[^\\\s]*$", url or ""))


@bp.route("/login", methods=["GET", "POST"])
def login():
    erreur = None
    if request.method == "POST":
        email = request.form.get("email", "")
        mdp = request.form.get("mdp", "")
        conn = get_connection()
        try:
            if auth.connexion_bloquee(conn, email):
                return render_template("login.html", erreur=BLOQUE), 429
            u = auth.authentifier(conn, email, mdp)
            auth.noter_connexion(conn, email, bool(u))
        finally:
            conn.close()
        if u:
            auth.ouvrir_session(u)
            nxt = request.args.get("next")
            return redirect(nxt if _page_interne(nxt) else url_for("dashboard.page_dashboard"))
        erreur = "Identifiants incorrects."
    return render_template("login.html", erreur=erreur)


@bp.route("/mot-de-passe", methods=["GET", "POST"])
@auth.login_requis
def mot_de_passe():
    """Changement de son propre mot de passe. Déconnecte ses autres sessions."""
    user = auth.utilisateur_courant()
    erreur, ok = None, False
    if request.method == "POST":
        actuel, nouveau, encore = (request.form.get(k, "") for k in ("actuel", "nouveau", "encore"))
        conn = get_connection()
        try:
            if auth.connexion_bloquee(conn, user["email"]):
                erreur = BLOQUE
            elif not auth.authentifier(conn, user["email"], actuel):
                auth.noter_connexion(conn, user["email"], False)
                erreur = "Le mot de passe actuel est incorrect."
            elif len(nouveau) < MDP_MIN:
                erreur = f"Le nouveau mot de passe doit faire au moins {MDP_MIN} caractères."
            elif nouveau != encore:
                erreur = "Les deux nouveaux mots de passe sont différents."
            elif nouveau == actuel:
                erreur = "Le nouveau mot de passe est identique à l'actuel."
            else:
                auth.changer_mdp(conn, user["id"], nouveau)
                auth.ouvrir_session(auth.trouver_utilisateur(conn, user["email"]))
                ok = True
        finally:
            conn.close()
    return render_template("mot_de_passe.html", user=user, erreur=erreur, ok=ok, mdp_min=MDP_MIN)


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
