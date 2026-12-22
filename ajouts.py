"""ajouts.py — Tireurs ajoutés à la main par le secrétariat (hors sélection SelecGE).

Épreuves open : un club peut demander au secrétariat d'inscrire un tireur absent
de la liste (Clément, 2026-12-22). Impossible sur une épreuve à quota. Le tireur rejoint
la compétition comme les autres. `qualifie.ajoute_par` le distingue : un ré-import SelecGE ne le signale
pas « absent du dernier envoi », et le secrétariat peut le retirer.
"""
import re

from champs import champs_tireur
from clubs import cle
from horloge import horodatage
from import_selecge import _ensure_confirmation
from saisie import SaisieInvalide, _texte, valider

_OPEN = re.compile(r"\bopen\b", re.IGNORECASE)
_GENRES = {"Hommes": "H", "Dames": "D"}
PRESENCES = {"attente": None, "oui": True, "non": False}


class AjoutRefuse(Exception):
    """`a_confirmer` : l'ajout reste possible si le secrétariat insiste."""
    def __init__(self, message, code=400, a_confirmer=False):
        super().__init__(message)
        self.code, self.a_confirmer = code, a_confirmer


def epreuves_open(conn, comp):
    """[{genre, section}] : sections open de la compétition, seules où l'on peut ajouter.

    Une même compétition peut être à quota en Hommes et open en Dames, ou open
    pour une seule catégorie vétérans (Clément, 2026-12-22). L'information vient
    de SelecGE : titre de la section (« ÉPREUVE OPEN … », « Open (référence) — V4 »)
    ou texte placé sous ce titre dans le rappel (« Compétition open … »).
    Sans mention open, l'épreuve est considérée à quota.
    """
    ouvertes, genre, titre = set(), None, None
    for ligne in (comp["rappel"] or "").splitlines():
        ligne = ligne.strip()
        if ligne in _GENRES:
            genre, titre = _GENRES[ligne], None
        elif ligne.startswith("•"):
            titre = cle(ligne[1:])
        elif titre and _OPEN.search(ligne):
            ouvertes.add((genre, titre))
    return [{"genre": r["genre"], "section": r["section"]} for r in conn.execute(
        "SELECT genre, section, MIN(id) FROM qualifie WHERE competition_id=? AND section IS NOT NULL "
        "AND ajoute_par IS NULL AND absent_import IS NULL GROUP BY genre, section "
        "ORDER BY genre='D', MIN(id)", (comp["id"],)).fetchall()
        if _OPEN.search(r["section"]) or (r["genre"], cle(r["section"])) in ouvertes]


def suivre_sections(conn, comp_id):
    """Après un ré-import : un titre de section réécrit (accents, casse) l'est aussi
    pour les tireurs ajoutés, sinon la page club afficherait deux groupes."""
    actuelles = {(r["genre"], cle(r["section"])): r["section"] for r in conn.execute(
        "SELECT DISTINCT genre, section FROM qualifie WHERE competition_id=? "
        "AND section IS NOT NULL AND ajoute_par IS NULL AND absent_import IS NULL", (comp_id,))}
    for r in conn.execute("SELECT id, genre, section FROM qualifie WHERE competition_id=? "
                          "AND ajoute_par IS NOT NULL", (comp_id,)).fetchall():
        neuve = actuelles.get((r["genre"], cle(r["section"])))
        if neuve and neuve != r["section"]:
            conn.execute("UPDATE qualifie SET section=? WHERE id=?", (neuve, r["id"]))


def ajouter(conn, comp_id, data, par):
    """Ajoute un tireur, et son club à la compétition si besoin. Aucun mail n'est envoyé."""
    comp = conn.execute("SELECT * FROM competition WHERE id=?", (comp_id,)).fetchone()
    if comp is None:
        raise AjoutRefuse("Compétition introuvable", 404)
    if comp["archivee"]:
        raise AjoutRefuse("Compétition archivée : restaurez-la pour ajouter un tireur", 409)
    if comp["format"] != "individuel":
        raise AjoutRefuse("L'ajout d'un tireur concerne les épreuves individuelles", 409)
    club_id = data.get("club_id")
    club = conn.execute("SELECT id, nom FROM club WHERE id=?", (club_id,)).fetchone() \
        if type(club_id) is int else None
    if club is None:
        raise AjoutRefuse("Choisissez un club")
    try:
        nom, prenom = _texte(data.get("nom")).upper(), _texte(data.get("prenom"))
    except SaisieInvalide as e:
        raise AjoutRefuse(str(e))
    if not cle(nom) or not cle(prenom):
        raise AjoutRefuse("Nom et prénom sont obligatoires")
    if data.get("presence", "attente") not in PRESENCES:
        raise AjoutRefuse("Participation invalide")
    present = PRESENCES[data.get("presence", "attente")]
    possibles = epreuves_open(conn, comp)
    if not possibles:
        raise AjoutRefuse("Épreuve soumise à quota : ajout impossible", 409)
    genre, section = data.get("genre"), data.get("section")
    if {"genre": genre, "section": section} not in possibles:
        if genre in ("H", "D") and genre not in {e["genre"] for e in possibles}:
            raise AjoutRefuse(("Hommes" if genre == "H" else "Dames")
                              + " : épreuve soumise à quota, ajout impossible", 409)
        raise AjoutRefuse("Choisissez une épreuve open")

    for r in conn.execute("SELECT q.nom, q.prenom, q.club_id, cl.nom AS club FROM qualifie q "
                          "JOIN club cl ON cl.id=q.club_id WHERE q.competition_id=?",
                          (comp_id,)).fetchall():
        if (cle(r["nom"]), cle(r["prenom"])) != (cle(nom), cle(prenom)):
            continue
        if r["club_id"] == club_id:
            raise AjoutRefuse(f"{nom} {prenom} est déjà dans la liste de ce club", 409)
        if not data.get("forcer"):
            raise AjoutRefuse(f"{nom} {prenom} est déjà dans la liste, au club {r['club']}",
                              409, a_confirmer=True)

    saisie = None
    if present is not None:
        try:
            (saisie,), _ = valider([{"qualifie_id": 0, "present": present,
                                     "taille_veste": data.get("taille_veste"),
                                     "categorie_age": data.get("categorie_age")}], [])
        except SaisieInvalide as e:
            raise AjoutRefuse(str(e))
        for c in champs_tireur(comp["categorie"], comp["nom"]):
            if present and c.get("required") and saisie[c["key"]] not in c["options"]:
                raise AjoutRefuse(f"« {c['label']} » est obligatoire pour un tireur confirmé")

    quand = horodatage()
    qid = conn.execute(
        "INSERT INTO qualifie(competition_id,club_id,nom,prenom,section,genre,ajoute_par,ajoute_le)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (comp_id, club_id, nom, prenom, section, genre, par, quand)).lastrowid
    stats = {"confirmations_creees": 0}
    _ensure_confirmation(conn, comp_id, club_id, stats)
    conf_id = conn.execute("SELECT id FROM confirmation WHERE competition_id=? AND club_id=?",
                           (comp_id, club_id)).fetchone()["id"]
    if saisie:
        conn.execute("INSERT INTO participation_tireur"
                     "(confirmation_id,qualifie_id,present,taille_veste,categorie_age) VALUES (?,?,?,?,?)",
                     (conf_id, qid, int(present), saisie["taille_veste"], saisie["categorie_age"]))
        # Comme une correction : une page club déjà ouverte devra être rechargée,
        # sinon son envoi effacerait la réponse saisie ici.
        conn.execute("UPDATE confirmation SET statut='confirmee', corrige_par=?, date_correction=? "
                     "WHERE id=?", (par, quand, conf_id))
    if comp["arme"]:
        conn.execute("INSERT OR IGNORE INTO club_arme(club_id, arme) VALUES (?,?)",
                     (club_id, comp["arme"]))
    conn.commit()
    return {"qualifie_id": qid, "confirmation_id": conf_id, "nom": nom, "prenom": prenom,
            "club": club["nom"], "club_ajoute": bool(stats["confirmations_creees"])}
