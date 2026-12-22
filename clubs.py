"""clubs.py — Annuaire des clubs (nom, correspondant, mails), export/import Excel.

Les adresses vivent en base (table club). Le secrétariat les modifie sur la
page /clubs, ou en masse : export Excel → modification → import avec aperçu.

Import (choix Clément, 2026-12-18) :
- rapprochement par nom de club (casse, accents et ponctuation ignorés) ;
- un club inconnu est ajouté, un club connu est mis à jour ;
- un club de la base absent du fichier est seulement signalé : jamais supprimé ;
- « Mail » obligatoire ; « Correspondant » et « Mail secondaire » vides = effacés.
"""
import csv
import io
import os
import re
import unicodedata

COLONNES = ("Club", "Correspondant", "Mail", "Mail secondaire", "Armes")
ARMES = (("fleuret", "Fleuret"), ("epee", "Épée"), ("sabre", "Sabre"), ("sabre_laser", "Sabre laser"))
_ARME_PAR_LIB = {"fleuret": "fleuret", "epee": "epee", "sabre": "sabre",
                 "sabre laser": "sabre_laser", "sabre_laser": "sabre_laser", "laser": "sabre_laser"}
CHAMPS = ("correspondant", "email", "email2")

_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")

# En-têtes acceptés à l'import (normalisés) → champ
_ENTETES = {
    "club": "nom", "nom": "nom", "nom du club": "nom",
    "correspondant": "correspondant", "contact": "correspondant",
    "mail": "email", "email": "email", "e mail": "email", "adresse mail": "email",
    "mail principal": "email",
    "mail secondaire": "email2", "email secondaire": "email2", "mail 2": "email2",
    "email2": "email2", "e mail secondaire": "email2",
    "armes": "armes", "arme": "armes",
}


def placeholder():
    """Adresse provisoire donnée aux clubs créés par l'import SelecGE."""
    return os.environ.get("CLUB_EMAIL_PLACEHOLDER", "atrcrege@gmail.com").strip().lower()


def cle(nom):
    """Clé de rapprochement : minuscules, sans accents ni ponctuation."""
    s = unicodedata.normalize("NFKD", str(nom or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s.lower()).split())


def email_valide(e):
    return bool(_EMAIL_RE.match(e or ""))


def _propre(v):
    if v is None:
        return ""
    return " ".join(str(v).split())


def destinataires(email, email2=None):
    """Adresses d'envoi d'un club : principale puis secondaire, sans doublon."""
    out = []
    for e in (email, email2):
        e = (e or "").strip()
        if e and e.lower() not in [x.lower() for x in out]:
            out.append(e)
    return out


def adresses_envoi(email, email2=None):
    """Adresses où un mail au club arrive vraiment : l'adresse provisoire est exclue."""
    return [e for e in destinataires(email, email2) if e.lower() != placeholder()]


def lister(conn):
    ph = placeholder()
    rows = conn.execute(
        "SELECT id, nom, correspondant, email, email2 FROM club ORDER BY nom COLLATE NOCASE"
    ).fetchall()
    armes = {}
    for r in conn.execute("SELECT club_id, arme FROM club_arme"):
        armes.setdefault(r["club_id"], set()).add(r["arme"])
    ordre = [a for a, _ in ARMES]
    return [{**dict(r), "a_renseigner": (r["email"] or "").strip().lower() in ("", ph),
             "armes": [a for a in ordre if a in armes.get(r["id"], ())]}
            for r in rows]


def lire_armes(texte):
    """« Fleuret, Épée » → ['fleuret', 'epee'] ; libellés inconnus ignorés."""
    out = []
    for morceau in re.split(r"[,;/]+", str(texte or "")):
        a = _ARME_PAR_LIB.get(cle(morceau))
        if a and a not in out:
            out.append(a)
    return out


def definir_armes(conn, club_id, armes, commit=True):
    valides = {a for a, _ in ARMES}
    conn.execute("DELETE FROM club_arme WHERE club_id=?", (club_id,))
    for a in armes:
        if a in valides:
            conn.execute("INSERT OR IGNORE INTO club_arme(club_id, arme) VALUES (?,?)", (club_id, a))
    if commit:
        conn.commit()


def verifier(nom, email, email2):
    """Liste d'erreurs (vide si OK) pour une fiche club."""
    err = []
    if not nom:
        err.append("nom du club manquant")
    if not email:
        err.append("mail manquant")
    elif not email_valide(email):
        err.append(f"mail invalide : {email}")
    if email2 and not email_valide(email2):
        err.append(f"mail secondaire invalide : {email2}")
    return err


def modifier(conn, club_id, correspondant, email, email2, nom=None):
    """Met à jour une fiche. Retourne la liste d'erreurs (rien n'est écrit si erreur)."""
    row = conn.execute("SELECT nom, email FROM club WHERE id=?", (club_id,)).fetchone()
    if row is None:
        return ["club introuvable"]
    if email is None:  # non transmis : on garde l'adresse actuelle (ex. provisoire)
        email = row["email"]
    nom = _propre(nom) or row["nom"]
    correspondant, email, email2 = _propre(correspondant), _propre(email), _propre(email2)
    err = verifier(nom, email, email2)
    if not err and nom != row["nom"] and _nom_pris(conn, nom, club_id):
        err.append(f"un autre club porte déjà ce nom : {_nom_pris(conn, nom, club_id)}")
    if err:
        return err
    conn.execute("UPDATE club SET nom=?, correspondant=?, email=?, email2=? WHERE id=?",
                 (nom, correspondant or None, email, email2 or None, club_id))
    if cle(nom) != cle(row["nom"]):  # SelecGE peut encore envoyer l'ancien nom
        conn.execute("INSERT OR REPLACE INTO club_alias(cle, club_id) VALUES (?,?)",
                     (cle(row["nom"]), club_id))
        conn.execute("DELETE FROM club_alias WHERE cle=?", (cle(nom),))
    conn.commit()
    return []


def _nom_pris(conn, nom, sauf_id=None):
    k = cle(nom)
    for c in conn.execute("SELECT id, nom FROM club"):
        if c["id"] != sauf_id and cle(c["nom"]) == k:
            return c["nom"]
    return None


def ajouter(conn, nom, correspondant, email, email2):
    """Ajoute un club. Retourne (id, erreurs)."""
    nom, correspondant = _propre(nom), _propre(correspondant)
    email, email2 = _propre(email).lower(), _propre(email2).lower()
    err = verifier(nom, email, email2)
    if not err and _nom_pris(conn, nom):
        err.append(f"ce club existe déjà : {_nom_pris(conn, nom)}")
    if err:
        return None, err
    cur = conn.execute("INSERT INTO club(nom, correspondant, email, email2) VALUES (?,?,?,?)",
                       (nom, correspondant or None, email, email2 or None))
    conn.commit()
    return cur.lastrowid, []


def supprimer(conn, club_id):
    """Supprime un club SANS historique. Refus si le club a des tireurs ou des
    confirmations (même archivées) : la suppression effacerait cet historique en cascade."""
    row = conn.execute("SELECT nom FROM club WHERE id=?", (club_id,)).fetchone()
    if row is None:
        return ["club introuvable"]
    comps = conn.execute(
        "SELECT DISTINCT co.nom, co.archivee FROM competition co "
        "WHERE co.id IN (SELECT competition_id FROM qualifie WHERE club_id=? "
        "                UNION SELECT competition_id FROM confirmation WHERE club_id=?)",
        (club_id, club_id)).fetchall()
    if comps:
        actives = [c["nom"] for c in comps if not c["archivee"]]
        if actives:
            return [f"suppression impossible : le club a des tireurs dans {len(actives)} "
                    f"compétition(s) en cours ({', '.join(actives[:3])}"
                    f"{'…' if len(actives) > 3 else ''})"]
        return [f"suppression impossible : le club figure dans {len(comps)} compétition(s) "
                "archivée(s). Purge d'abord la saison concernée (tableau de bord, archives)."]
    conn.execute("DELETE FROM club WHERE id=?", (club_id,))
    conn.commit()
    return []


# -- Export -------------------------------------------------------------

def exporter_xlsx(conn):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from classeur import ajouter_ligne
    wb = Workbook()
    ws = wb.active
    ws.title = "Clubs"
    ajouter_ligne(ws, list(COLONNES) + ["À renseigner"])
    lib = dict(ARMES)
    for c in ws[1]:
        c.font = Font(bold=True)
    for c in lister(conn):
        ajouter_ligne(ws, [c["nom"], c["correspondant"] or "", c["email"] or "", c["email2"] or "",
                   ", ".join(lib[a] for a in c["armes"]),
                   "oui (adresse provisoire)" if c["a_renseigner"] else ""])
    for col, larg in zip("ABCDEF", (42, 28, 36, 36, 28, 24)):
        ws.column_dimensions[col].width = larg
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# -- Import -------------------------------------------------------------

def _lignes_xlsx(contenu):
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(contenu), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    return [list(r) for r in ws.iter_rows(values_only=True)]


def _lignes_csv(contenu):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            texte = contenu.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialecte = csv.Sniffer().sniff(texte[:2048], delimiters=";,\t")
    except csv.Error:
        class dialecte(csv.excel):
            delimiter = ";"
    return [r for r in csv.reader(io.StringIO(texte), dialecte)]


def lire_fichier(contenu, nom_fichier):
    """Lit un .xlsx ou .csv → (lignes, erreurs). lignes = [{ligne, nom, correspondant, email, email2}]."""
    ext = os.path.splitext(nom_fichier or "")[1].lower()
    try:
        brut = _lignes_csv(contenu) if ext in (".csv", ".txt") else _lignes_xlsx(contenu)
    except Exception:
        return [], ["Fichier illisible : attendu un Excel (.xlsx) ou un CSV."]
    # Ligne d'en-tête = première ligne qui contient une colonne Club et une colonne Mail
    for i, r in enumerate(brut[:10]):
        idx = {}
        for j, v in enumerate(r):
            champ = _ENTETES.get(cle(v))
            if champ and champ not in idx:
                idx[champ] = j
        if "nom" in idx and "email" in idx:
            break
    else:
        return [], ["En-têtes introuvables : il faut au moins les colonnes « Club » et « Mail »."]
    lignes = []
    for k, r in enumerate(brut[i + 1:], start=i + 2):
        val = {ch: _propre(r[j]) if j < len(r) else "" for ch, j in idx.items()}
        if not any(val.values()):
            continue
        lignes.append({"ligne": k, "nom": val.get("nom", ""),
                       "correspondant": val.get("correspondant", ""),
                       "email": val.get("email", "").lower(),
                       "email2": val.get("email2", "").lower(),
                       # None = pas de colonne Armes ou cellule vide : armes inchangées
                       "armes": lire_armes(val["armes"]) if val.get("armes") else None})
    return lignes, []


def apercu(conn, lignes):
    """Compare le fichier à la base, sans rien écrire."""
    base = {cle(c["nom"]): c for c in lister(conn)}
    noms = {c["id"]: k for k, c in base.items()}
    alias = {r["cle"]: noms[r["club_id"]] for r in conn.execute("SELECT * FROM club_alias")}
    vus, ajouts, modifs, identiques, erreurs = set(), [], [], 0, []
    for l in lignes:
        err = verifier(l["nom"], l["email"], l["email2"])
        k = cle(l["nom"])
        if k not in base:  # ancien nom d'un club renommé
            k = alias.get(k, k)
        if not err and k in vus:
            err = ["club présent deux fois dans le fichier"]
        if err:
            erreurs.append({"ligne": l["ligne"], "club": l["nom"], "erreurs": err})
            continue
        vus.add(k)
        actuel = base.get(k)
        if actuel is None:
            ajouts.append({"club": l["nom"], "correspondant": l["correspondant"],
                           "email": l["email"], "email2": l["email2"],
                           "armes": l.get("armes") or []})
            continue
        changements = {}
        for ch in CHAMPS:
            avant, apres = (actuel[ch] or "").strip(), l[ch]
            if (avant.lower() if "email" in ch else avant) != (apres.lower() if "email" in ch else apres):
                changements[ch] = {"avant": avant, "apres": apres}
        if l.get("armes") is not None and l["armes"] != actuel["armes"]:
            lib = dict(ARMES)
            changements["armes"] = {"avant": ", ".join(lib[a] for a in actuel["armes"]),
                                    "apres": ", ".join(lib[a] for a in l["armes"])}
            changements["armes"]["_liste"] = l["armes"]
        if changements:
            modifs.append({"id": actuel["id"], "club": actuel["nom"], "changements": changements})
        else:
            identiques += 1
    absents = [c["nom"] for k, c in base.items() if k not in vus]
    return {"ajouts": ajouts, "modifications": modifs, "identiques": identiques,
            "absents": sorted(absents, key=str.lower), "erreurs": erreurs}


def appliquer(conn, lignes):
    """Applique l'import (ajouts + modifications). Les lignes en erreur sont ignorées."""
    ap = apercu(conn, lignes)
    for a in ap["ajouts"]:
        cid = conn.execute("INSERT INTO club(nom, correspondant, email, email2) VALUES (?,?,?,?)",
                           (a["club"], a["correspondant"] or None, a["email"],
                            a["email2"] or None)).lastrowid
        definir_armes(conn, cid, a["armes"], commit=False)
    for m in ap["modifications"]:
        ch_armes = m["changements"].pop("armes", None)
        if ch_armes is not None:
            definir_armes(conn, m["id"], ch_armes["_liste"], commit=False)
        sets = {ch: v["apres"] or None for ch, v in m["changements"].items()}
        if sets:
            conn.execute(
                "UPDATE club SET " + ", ".join(f"{ch}=?" for ch in sets) + " WHERE id=?",
                (*sets.values(), m["id"]))
    conn.commit()
    return ap
