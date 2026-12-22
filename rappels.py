"""
rappels.py — Relances automatiques des clubs non confirmés (3.2).

Pour chaque confirmation restée `en_attente`, ou validée avec des tireurs encore
« Sans réponse » (Clément, 2026-12-22), on relance le club quand la date_limite tombe exactement à J-10, J-7 ou J-3. À lancer une fois par jour
(cron) :

    python rappels.py                 # envoie selon la date du jour
    BASE_URL=https://... python rappels.py

L'email part vers l'adresse du club et contient son lien magique /c/<token>.
Envoi best-effort (mailer) : une panne SMTP n'interrompt pas la boucle.
"""
import datetime
import os

from db import get_connection
from mailer import notifier_rappel_club

# Jours avant date_limite déclenchant une relance.
JOURS_RAPPEL = (10, 7, 3)


def base_url():
    return os.environ.get("BASE_URL", "http://127.0.0.1:5002").rstrip("/")


def _parse_date(s):
    # Les dates SelecGE arrivent en texte libre (« vendredi 23 mai 2026 »).
    from archives import parse_date
    return parse_date(s)


def tireurs_sans_reponse(conn, confirmation_id):
    """Noms des qualifiés du club sans réponse (ni confirmés, ni désistés)."""
    return [f"{r['prenom']} {r['nom']}".strip() for r in conn.execute(
        "SELECT q.nom, q.prenom FROM confirmation cf "
        "JOIN qualifie q ON q.competition_id = cf.competition_id AND q.club_id = cf.club_id "
        "WHERE cf.id = ? AND NOT EXISTS (SELECT 1 FROM participation_tireur pt "
        "  WHERE pt.confirmation_id = cf.id AND pt.qualifie_id = q.id) "
        "ORDER BY q.equipe, q.rang, q.nom", (confirmation_id,)).fetchall()]


def _manquants(conn, conf):
    """None si la confirmation n'attend plus rien ; [] si le club n'a pas du tout
    répondu ; sinon les tireurs restés « Sans réponse » d'une réponse partielle."""
    if conf["statut"] == "en_attente":
        return []
    return tireurs_sans_reponse(conn, conf["id"]) or None


def clubs_a_relancer(conn, today, jours=JOURS_RAPPEL):
    """Confirmations en attente ou partielles dont date_limite tombe à J-{jours}.

    Retourne une liste de dicts : token, club_nom, club_email, competition_nom,
    date_limite, jours_restants, manquants (tireurs sans réponse si partiel).
    """
    rows = conn.execute(
        "SELECT cf.id, cf.token, cf.statut, cl.nom AS club_nom, cl.email AS club_email, cl.email2 AS club_email2, "
        "       co.nom AS competition_nom, co.date_limite, co.rappel "
        "FROM confirmation cf "
        "JOIN club cl ON cl.id = cf.club_id "
        "JOIN competition co ON co.id = cf.competition_id "
        "WHERE co.archivee = 0"
    ).fetchall()

    from clubs import destinataires
    cibles = []
    for r in rows:
        limite = _parse_date(r["date_limite"])
        if limite is None:
            continue
        restants = (limite - today).days
        if restants not in jours:
            continue
        manquants = _manquants(conn, r)
        if manquants is not None:
            cibles.append({
                "id": r["id"],
                "token": r["token"],
                "club_nom": r["club_nom"],
                "club_email": destinataires(r["club_email"], r["club_email2"]),
                "competition_nom": r["competition_nom"],
                "date_limite": r["date_limite"],
                "jours_restants": restants,
                "rappel": r["rappel"],
                "manquants": manquants,
            })
    return cibles


def envoyer_rappels(conn, today=None, url=None):
    """Envoie les relances du jour. Retourne la liste des résultats par cible."""
    today = today or datetime.date.today()
    url = (url or base_url()).rstrip("/")
    resultats = []
    from evenement import confirmations_liees
    deja = set()  # confirmations déjà couvertes par un mail commun aujourd'hui
    for c in clubs_a_relancer(conn, today):
        if c["id"] in deja:
            continue
        # Indiv + équipes du même événement encore incomplètes : un seul mail,
        # un seul lien (la page regroupe les deux).
        autres = []
        for a in confirmations_liees(conn, c["id"]):
            manquants = _manquants(conn, a)
            if manquants is not None:
                autres.append({**a, "manquants": manquants})
        deja.update(a["id"] for a in autres)
        lien = f"{url}/c/{c['token']}"
        notif = notifier_rappel_club(
            c["club_email"], c["club_nom"], c["competition_nom"],
            c["date_limite"], c["jours_restants"], lien, rappel=c["rappel"],
            autres=autres, manquants=c["manquants"])
        resultats.append({**c, "lien": lien,
                          "sent": notif["sent"], "dry_run": notif["dry_run"],
                          "error": notif["error"]})
    return resultats


def run():
    """Point d'entrée CLI / cron : envoie les relances du jour et journalise."""
    conn = get_connection()
    try:
        res = envoyer_rappels(conn)
    finally:
        conn.close()
    stamp = datetime.date.today().isoformat()
    if not res:
        print(f"[{stamp}] Aucune relance à envoyer aujourd'hui.")
    for r in res:
        etat = "DRY-RUN" if r["dry_run"] else ("ENVOYÉ" if r["sent"] else f"ERREUR ({r['error']})")
        print(f"[{stamp}] [{etat}] J-{r['jours_restants']} {r['club_nom']:<30} {r['competition_nom']}")
    return res


if __name__ == "__main__":
    run()
