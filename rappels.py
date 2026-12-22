"""
rappels.py — Relances automatiques des clubs non confirmés (3.2).

Pour chaque confirmation restée `en_attente`, ou validée avec des tireurs encore
« Sans réponse » (Clément, 2026-12-22), on relance le club à J-10, J-7 et J-3
de la date limite. Un jour manqué est rattrapé au passage suivant, et chaque
relance n'est envoyée qu'une fois (table relance). À lancer une fois par jour
(cron) :

    python rappels.py                 # envoie selon la date du jour
    BASE_URL=https://... python rappels.py

L'email part vers l'adresse du club et contient son lien magique /c/<token>.
Envoi best-effort (mailer) : une panne SMTP n'interrompt pas la boucle.
"""
import datetime
import os

from db import get_connection
from mailer import noter_envoi, notifier_rappel_club
from horloge import aujourdhui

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


def _palier_du(limite, today, cree_le, lien_envoye_le, jours=JOURS_RAPPEL):
    """Palier de relance à envoyer aujourd'hui (10, 7 ou 3), ou None.

    Le jour même du palier, ou plus tard si ce jour a été manqué (site en panne,
    échec d'envoi). Pas de rattrapage si le club a été ajouté ou a reçu son lien
    depuis : il vient d'être prévenu.
    """
    restants = (limite - today).days
    dus = [p for p in jours if 1 <= restants <= p]
    if not dus:
        return None
    palier = min(dus)
    if restants < palier:
        jour_prevu = (limite - datetime.timedelta(days=palier)).isoformat()
        if any((d or "")[:10] >= jour_prevu for d in (cree_le, lien_envoye_le)):
            return None
    return palier


def clubs_a_relancer(conn, today, jours=JOURS_RAPPEL):
    """Confirmations en attente ou partielles à relancer aujourd'hui.

    Retourne une liste de dicts : token, club_nom, club_email, competition_nom,
    date_limite, jours_restants, palier, manquants (tireurs sans réponse si partiel).
    """
    rows = conn.execute(
        "SELECT cf.id, cf.token, cf.statut, cf.cree_le, cf.lien_envoye_le, "
        "       cl.nom AS club_nom, cl.email AS club_email, cl.email2 AS club_email2, "
        "       co.nom AS competition_nom, co.date_limite, co.rappel "
        "FROM confirmation cf "
        "JOIN club cl ON cl.id = cf.club_id "
        "JOIN competition co ON co.id = cf.competition_id "
        "WHERE co.archivee = 0"
    ).fetchall()

    from clubs import adresses_envoi
    cibles = []
    for r in rows:
        limite = _parse_date(r["date_limite"])
        if limite is None:
            continue
        palier = _palier_du(limite, today, r["cree_le"], r["lien_envoye_le"], jours)
        if palier is None or conn.execute(
                "SELECT 1 FROM relance WHERE confirmation_id=? AND palier=? AND date_limite=?",
                (r["id"], palier, limite.isoformat())).fetchone():
            continue
        manquants = _manquants(conn, r)
        if manquants is not None:
            cibles.append({
                "id": r["id"],
                "token": r["token"],
                "club_nom": r["club_nom"],
                "club_email": adresses_envoi(r["club_email"], r["club_email2"]),
                "competition_nom": r["competition_nom"],
                "date_limite": r["date_limite"],
                "limite_iso": limite.isoformat(),
                "jours_restants": (limite - today).days,
                "palier": palier,
                "rappel": r["rappel"],
                "manquants": manquants,
            })
    return cibles


def envoyer_rappels(conn, today=None, url=None):
    """Envoie les relances du jour. Retourne la liste des résultats par cible.

    Une relance partie est enregistrée : un second appel ne la renvoie pas. Une
    relance en échec ne l'est pas : elle est retentée au prochain appel.
    """
    today = today or aujourdhui()
    url = (url or base_url()).rstrip("/")
    resultats = []
    from evenement import confirmations_liees
    cibles = clubs_a_relancer(conn, today)
    par_id = {c["id"]: c for c in cibles}
    deja = set()  # confirmations déjà couvertes par un mail commun aujourd'hui
    for c in cibles:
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
        couvertes = [c["id"]] + [a["id"] for a in autres]
        if notif["sent"]:
            conn.executemany(
                "INSERT OR IGNORE INTO relance(confirmation_id, palier, date_limite, envoyee_le)"
                " VALUES (?,?,?,?)",
                [(i, par_id[i]["palier"], par_id[i]["limite_iso"], today.isoformat())
                 for i in couvertes if i in par_id])
            conn.commit()
        noter_envoi(conn, couvertes, "Relance", ("club", notif))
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
    stamp = aujourdhui().isoformat()
    if not res:
        print(f"[{stamp}] Aucune relance à envoyer aujourd'hui.")
    for r in res:
        etat = "DRY-RUN" if r["dry_run"] else ("ENVOYÉ" if r["sent"] else f"ERREUR ({r['error']})")
        print(f"[{stamp}] [{etat}] J-{r['jours_restants']} {r['club_nom']:<30} {r['competition_nom']}")
    return res


if __name__ == "__main__":
    run()
