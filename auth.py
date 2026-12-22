"""auth.py — Authentification par session + rôles (admin / secrétariat).

Mots de passe hachés via werkzeug (fourni par Flask). Deux décorateurs :
  - login_requis     : pages HTML — redirige vers /login si non connecté
  - api_auth(*roles) : endpoints JSON — 401 si non connecté, 403 si mauvais rôle
"""
import hashlib
import time
from functools import wraps

from flask import g, session, redirect, url_for, request, jsonify
from werkzeug.security import generate_password_hash, check_password_hash

from db import get_connection


def hash_mdp(mdp):
    return generate_password_hash(mdp)


def creer_utilisateur(conn, email, nom, mdp, role):
    """Crée un compte. role ∈ {'admin','secretariat'}. email normalisé."""
    if role not in ("admin", "secretariat"):
        raise ValueError(f"role invalide : {role!r}")
    conn.execute(
        "INSERT INTO utilisateur(email, nom, mdp_hash, role) VALUES (?,?,?,?)",
        (email.strip().lower(), nom, hash_mdp(mdp), role),
    )
    conn.commit()


def trouver_utilisateur(conn, email):
    return conn.execute(
        "SELECT * FROM utilisateur WHERE email = ?", (email.strip().lower(),)
    ).fetchone()


def authentifier(conn, email, mdp):
    """Retourne la ligne utilisateur si email+mdp valides, sinon None."""
    u = trouver_utilisateur(conn, email)
    if u and check_password_hash(u["mdp_hash"], mdp):
        return u
    return None


# Blocage temporaire : 5 échecs depuis une même adresse IP, ou 30 en tout pour un
# compte. Le second seuil est plus haut pour qu'un tiers ne puisse pas facilement
# bloquer le secrétariat en se trompant exprès.
FENETRE_ECHECS = 15 * 60
MAX_ECHECS_IP = 5
MAX_ECHECS_COMPTE = 30


def _ip():
    # PythonAnywhere place l'adresse du visiteur dans X-Real-IP (remote_addr = proxy).
    return (request.headers.get("X-Real-IP") or request.remote_addr or "?")[:64]


def connexion_bloquee(conn, email):
    ip, compte = conn.execute(
        "SELECT IFNULL(SUM(ip = ?), 0), COUNT(*) FROM echec_connexion WHERE email = ? AND quand > ?",
        (_ip(), email.strip().lower(), time.time() - FENETRE_ECHECS)).fetchone()
    return ip >= MAX_ECHECS_IP or compte >= MAX_ECHECS_COMPTE


def noter_connexion(conn, email, reussie):
    email = email.strip().lower()[:200]
    conn.execute("DELETE FROM echec_connexion WHERE quand <= ?", (time.time() - FENETRE_ECHECS,))
    if reussie:
        conn.execute("DELETE FROM echec_connexion WHERE email = ? AND ip = ?", (email, _ip()))
    else:
        conn.execute("INSERT INTO echec_connexion(email, ip, quand) VALUES (?,?,?)",
                     (email, _ip(), time.time()))
    conn.commit()


def changer_mdp(conn, user_id, mdp):
    conn.execute("UPDATE utilisateur SET mdp_hash=? WHERE id=?", (hash_mdp(mdp), user_id))
    conn.commit()


def _empreinte(mdp_hash):
    return hashlib.sha256(mdp_hash.encode()).hexdigest()[:16]


def ouvrir_session(u):
    session["user"] = {"id": u["id"], "emp": _empreinte(u["mdp_hash"])}
    g.pop("user", None)


def utilisateur_courant():
    """dict {id,email,nom,role} du compte connecté, ou None.

    Relu en base à chaque requête : un compte supprimé, un rôle changé ou un mot
    de passe modifié prend effet tout de suite sur les sessions ouvertes.
    """
    if "user" not in g:
        g.user = None
        s = session.get("user")
        if s:
            conn = get_connection()
            try:
                u = conn.execute("SELECT * FROM utilisateur WHERE id=?", (s.get("id"),)).fetchone()
            finally:
                conn.close()
            if u and s.get("emp") == _empreinte(u["mdp_hash"]):
                g.user = {k: u[k] for k in ("id", "email", "nom", "role")}
            else:
                session.clear()
    return g.user


def login_requis(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not utilisateur_courant():
            return redirect(url_for("auth.login", next=request.path))
        return f(*args, **kwargs)
    return wrapper


def api_auth(*roles):
    """Protège un endpoint JSON. Sans rôle listé => tout utilisateur connecté."""
    def deco(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            u = utilisateur_courant()
            if not u:
                return jsonify({"error": "non authentifié"}), 401
            if roles and u["role"] not in roles:
                return jsonify({"error": "accès refusé"}), 403
            return f(*args, **kwargs)
        return wrapper
    return deco
