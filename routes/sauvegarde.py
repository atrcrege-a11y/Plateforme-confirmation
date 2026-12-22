"""routes/sauvegarde.py — Copie complète de la base pour la sauvegarde externe.

Appelée chaque nuit par un script Google (outils/sauvegarde_drive.gs) qui range
la copie dans Google Drive (Clément, 2026-12-22). Le jeton est propre à cet
usage (env SAUVEGARDE_TOKEN), lu dans un en-tête pour ne pas finir dans les
journaux du serveur. Sans jeton configuré, l'adresse n'existe pas (404).
"""
import hashlib
import hmac
import os
import sqlite3
import tempfile

from flask import Blueprint, Response, abort, request

from db import get_connection

bp = Blueprint("sauvegarde", __name__)

ENTETE = "X-Sauvegarde-Token"
LONGUEUR_MIN = 24


def _autorise():
    attendu = os.environ.get("SAUVEGARDE_TOKEN", "")
    recu = request.headers.get(ENTETE, "")
    return (len(attendu) >= LONGUEUR_MIN and "CHANGEME" not in attendu
            and hmac.compare_digest(recu.encode(), attendu.encode()))


def copier_base():
    """Copie cohérente de la base (API backup de SQLite, sûre pendant une écriture)."""
    fd, chemin = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        source, copie = get_connection(), sqlite3.connect(chemin)
        try:
            source.backup(copie)
            etat = copie.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            copie.close()
            source.close()
        if etat != "ok":
            raise RuntimeError(f"copie de la base invalide : {etat}")
        with open(chemin, "rb") as f:
            return f.read()
    finally:
        os.remove(chemin)


@bp.route("/api/sauvegarde", methods=["GET"])
def api_sauvegarde():
    if not _autorise():
        abort(404)
    contenu = copier_base()
    return Response(contenu, mimetype="application/octet-stream", headers={
        "Content-Disposition": 'attachment; filename="plateforme.db"',
        "X-Sauvegarde-SHA256": hashlib.sha256(contenu).hexdigest(),
        "Cache-Control": "no-store",
    })
