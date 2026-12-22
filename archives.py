"""archives.py — Archivage des compétitions terminées et purge par saison.

Cycle : compétition active -> archivée (réversible, masquée du dashboard,
lien club en lecture seule, plus de relances) -> purgée (suppression
définitive, par saison, admin seulement, après export Excel de la saison).
"""
import datetime
import io
import re
import unicodedata

from horloge import aujourdhui, horodatage

SANS_DATE = "sans date"


def _now():
    return horodatage()


_MOIS = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
    "decembre": 12,
}


def _sans_accents(s):
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


def parse_date(s):
    """Date saisie dans SelecGE (texte libre) -> datetime.date, ou None.

    Formats acceptés : 2026-06-14, 14/06/2026, 14-06-2026, 14.06.26,
    « samedi 14 juin 2026 », « 1er mars 2027 ». Pour une plage
    (« 13 et 14 juin 2026 », « 13-14/06/2026 », « 30 janvier au 1er février
    2027 »), on garde le premier jour.
    """
    s = (s or "").strip()
    if not s:
        return None
    # Plage à cheval sur deux mois : l'année n'est écrite qu'à la fin.
    m = re.match(r"^(.*?\d.*?\S)\s+(?:au|et|&|-)\s+(.*\d{4})$", s, re.IGNORECASE)
    if m and not re.search(r"\d{4}", m.group(1)):
        fin = parse_date(m.group(2))
        for sep in (" ", "/"):
            debut = fin and parse_date(f"{m.group(1)}{sep}{fin.year}")
            if debut:
                return debut if debut <= fin else debut.replace(year=fin.year - 1)
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.search(r"(\d{1,2})(?:\s*(?:-|au|et|&)\s*\d{1,2})?[/.-](\d{1,2})[/.-](\d{2,4})", s)
        if m:
            d, mo, y = map(int, m.groups())
        else:
            t = _sans_accents(s.lower())
            m = re.search(r"(\d{1,2})(?:er)?(?:\s*(?:-|au|et|&)\s*\d{1,2}(?:er)?)?\s+([a-z]+)\.?\s+(\d{2,4})", t)
            if not m:
                return None
            tok = m.group(2)  # mois complet ou abrégé (« juil », « fevr »)
            mo = _MOIS.get(tok) or next(
                (n for nom, n in _MOIS.items() if len(tok) >= 3 and nom.startswith(tok)), None)
            if mo is None:
                return None
            d, y = int(m.group(1)), int(m.group(3))
    if y < 100:
        y += 2000
    try:
        return datetime.date(y, mo, d)
    except ValueError:
        return None


_parse = parse_date


def date_reference(date, date_limite):
    """Date de la compétition, à défaut sa date limite de confirmation."""
    return _parse(date) or _parse(date_limite)


def saison_de(date, date_limite=None):
    """Saison sportive '2025-2026' (1er septembre -> 31 août)."""
    d = date_reference(date, date_limite)
    if d is None:
        return SANS_DATE
    debut = d.year if d.month >= 9 else d.year - 1
    return f"{debut}-{debut + 1}"


def saison_courante(today=None):
    today = today or aujourdhui()
    return saison_de(today.isoformat())


def saison_suivante(saison):
    debut = int(saison.split("-")[0]) + 1
    return f"{debut}-{debut + 1}"


def saisons_disponibles(conn, archivees=False, today=None):
    """Saisons proposées au sélecteur, la plus récente d'abord, avec leur nombre
    de compétitions (actives ou archivées selon la vue). La saison en cours et
    la suivante sont toujours proposées, même vides."""
    courante = saison_courante(today)
    compte = {courante: 0, saison_suivante(courante): 0}
    for r in conn.execute(
            "SELECT date, date_limite FROM competition WHERE archivee=?",
            (1 if archivees else 0,)).fetchall():
        s = saison_de(r["date"], r["date_limite"])
        compte[s] = compte.get(s, 0) + 1
    datees = sorted((s for s in compte if s != SANS_DATE), reverse=True)
    if SANS_DATE in compte:
        datees.append(SANS_DATE)
    return [{"saison": s, "competitions": compte[s], "courante": s == courante}
            for s in datees]


def archiver(conn, comp_id):
    cur = conn.execute(
        "UPDATE competition SET archivee=1, date_archivage=? WHERE id=? AND archivee=0",
        (_now(), comp_id))
    conn.commit()
    return cur.rowcount


def restaurer(conn, comp_id):
    cur = conn.execute(
        "UPDATE competition SET archivee=0, date_archivage=NULL WHERE id=? AND archivee=1",
        (comp_id,))
    conn.commit()
    return cur.rowcount


def archiver_terminees(conn, today=None):
    """Archive les compétitions actives dont la date (ou date limite) est passée."""
    today = today or aujourdhui()
    ids = [r["id"] for r in conn.execute(
        "SELECT id, date, date_limite FROM competition WHERE archivee=0").fetchall()
        if (d := date_reference(r["date"], r["date_limite"])) is not None and d < today]
    stamp = _now()
    for i in ids:
        conn.execute("UPDATE competition SET archivee=1, date_archivage=? WHERE id=?", (stamp, i))
    conn.commit()
    return ids


def _archivees(conn, saison):
    return [r for r in conn.execute(
        "SELECT id, nom, categorie, format, arme, genre, date, lieu, date_limite, date_archivage "
        "FROM competition WHERE archivee=1 ORDER BY date, nom").fetchall()
        if saison_de(r["date"], r["date_limite"]) == saison]


def _peut_purger(comps, suivi):
    """Purge autorisée si un export a eu lieu après le dernier archivage de la saison."""
    if not comps or not suivi or not suivi["date_export"]:
        return False
    dernier = max(c["date_archivage"] or "" for c in comps)
    return suivi["date_export"] >= dernier


def saisons_archivees(conn):
    """Résumé par saison des compétitions archivées."""
    par_saison = {}
    for r in conn.execute(
            "SELECT date, date_limite FROM competition WHERE archivee=1").fetchall():
        s = saison_de(r["date"], r["date_limite"])
        par_saison[s] = par_saison.get(s, 0) + 1
    out = []
    for s in sorted(par_saison):
        suivi = conn.execute("SELECT * FROM archive_saison WHERE saison=?", (s,)).fetchone()
        out.append({
            "saison": s, "competitions": par_saison[s],
            "date_export": suivi["date_export"] if suivi else None,
            "exporte_par": suivi["exporte_par"] if suivi else None,
            "purge_possible": _peut_purger(_archivees(conn, s), suivi),
        })
    return out


def export_saison(conn, saison, par):
    """Classeur Excel de toutes les compétitions archivées d'une saison.

    Contient tous les clubs (confirmés ou non). Enregistre la date d'export,
    condition préalable à la purge.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from classeur import ajouter_ligne
    comps = _archivees(conn, saison)
    if not comps:
        return None
    gras = Font(bold=True)
    wb = Workbook()
    wc = wb.active
    wc.title = "Compétitions"
    wt = wb.create_sheet("Tireurs")
    wa = wb.create_sheet("Arbitres")
    entetes = {
        wc: ["Compétition", "Catégorie", "Format", "Arme", "Genre", "Date", "Lieu",
             "Date limite", "Clubs", "Clubs confirmés"],
        wt: ["Compétition", "Club", "Statut club", "Équipe", "Section", "Nom", "Prénom",
             "Participation", "Veste", "Catégorie d'âge"],
        wa: ["Compétition", "Club confirmant", "Nom", "Prénom", "Club arbitre", "Niveau"],
    }
    for ws, cols in entetes.items():
        ajouter_ligne(ws, cols)
        for c in ws[1]:
            c.font = gras
        for i in range(1, len(cols) + 1):
            ws.column_dimensions[chr(64 + i)].width = 20
    for comp in comps:
        n = conn.execute(
            "SELECT COUNT(*) AS t, SUM(statut='confirmee') AS c FROM confirmation "
            "WHERE competition_id=?", (comp["id"],)).fetchone()
        ajouter_ligne(wc, [comp["nom"], comp["categorie"], comp["format"], comp["arme"],
                   comp["genre"], comp["date"], comp["lieu"], comp["date_limite"],
                   n["t"], n["c"] or 0])
        for t in conn.execute(
                "SELECT cl.nom AS club, cf.statut, q.equipe, q.section, q.nom, q.prenom, "
                "       pt.present, pt.taille_veste, pt.categorie_age "
                "FROM qualifie q JOIN club cl ON cl.id = q.club_id "
                "LEFT JOIN confirmation cf ON cf.competition_id = q.competition_id "
                "     AND cf.club_id = q.club_id "
                "LEFT JOIN participation_tireur pt ON pt.qualifie_id = q.id "
                "     AND pt.confirmation_id = cf.id "
                "WHERE q.competition_id=? ORDER BY cl.nom, q.equipe, q.rang, q.nom",
                (comp["id"],)).fetchall():
            present = ("Sans réponse" if t["present"] is None
                       else ("Confirmé" if t["present"] else "Désisté"))
            ajouter_ligne(wt, [comp["nom"], t["club"],
                       "Confirmé" if t["statut"] == "confirmee" else "En attente",
                       t["equipe"], t["section"], t["nom"], t["prenom"], present,
                       t["taille_veste"] or "", t["categorie_age"] or ""])
        for a in conn.execute(
                "SELECT cl.nom AS club_confirmant, a.nom, a.prenom, a.club, a.niveau "
                "FROM arbitre a JOIN confirmation cf ON cf.id = a.confirmation_id "
                "JOIN club cl ON cl.id = cf.club_id "
                "WHERE cf.competition_id=? ORDER BY cl.nom, a.nom", (comp["id"],)).fetchall():
            ajouter_ligne(wa, [comp["nom"], a["club_confirmant"], a["nom"], a["prenom"],
                       a["club"], a["niveau"]])
    buf = io.BytesIO()
    wb.save(buf)
    conn.execute(
        "INSERT INTO archive_saison(saison, date_export, exporte_par) VALUES (?,?,?) "
        "ON CONFLICT(saison) DO UPDATE SET date_export=excluded.date_export, "
        "exporte_par=excluded.exporte_par",
        (saison, _now(), par))
    conn.commit()
    return buf.getvalue()


class PurgeRefusee(Exception):
    pass


def purger_saison(conn, saison, par):
    """Supprime définitivement les compétitions archivées d'une saison.

    Refuse si aucun export n'a été fait depuis le dernier archivage.
    Les clubs (référentiel) sont conservés.
    """
    comps = _archivees(conn, saison)
    if not comps:
        raise PurgeRefusee(f"Aucune compétition archivée pour la saison {saison}")
    suivi = conn.execute("SELECT * FROM archive_saison WHERE saison=?", (saison,)).fetchone()
    if not _peut_purger(comps, suivi):
        raise PurgeRefusee("Exportez la saison en Excel avant de la purger")
    ids = [c["id"] for c in comps]
    conn.execute(
        f"DELETE FROM competition WHERE id IN ({','.join('?' * len(ids))})", ids)
    conn.execute(
        "UPDATE archive_saison SET date_purge=?, purge_par=?, "
        "nb_purgees=IFNULL(nb_purgees,0)+? WHERE saison=?",
        (_now(), par, len(ids), saison))
    conn.commit()
    conn.execute("VACUUM")  # efface physiquement les données du fichier SQLite
    return len(ids)
