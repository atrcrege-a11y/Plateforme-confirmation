"""ajouts.py — Tireurs ajoutés à la main par le secrétariat (hors sélection SelecGE).

Épreuves open : un club peut demander au secrétariat d'inscrire un tireur absent
de la liste (Clément, 2026-12-22). Le tireur rejoint la compétition comme les
autres. `qualifie.ajoute_par` le distingue : un ré-import SelecGE ne le signale
pas « absent du dernier envoi », et le secrétariat peut le retirer.
"""
from champs import champs_tireur
from clubs import cle
from horloge import horodatage
from import_selecge import _ensure_confirmation
from saisie import SaisieInvalide, _texte, valider

SECTION_DEFAUT = "Ajout secrétariat"
PRESENCES = {"attente": None, "oui": True, "non": False}


class AjoutRefuse(Exception):
    """`a_confirmer` : l'ajout reste possible si le secrétariat insiste."""
    def __init__(self, message, code=400, a_confirmer=False):
        super().__init__(message)
        self.code, self.a_confirmer = code, a_confirmer


def _genre(conn, comp, demande):
    """Genre obligatoire dès que la compétition a des onglets Hommes / Dames."""
    presents = {r["genre"] for r in conn.execute(
        "SELECT DISTINCT genre FROM qualifie WHERE competition_id=?", (comp["id"],))}
    if presents and not presents & {"H", "D"}:
        return None  # liste sans genre : la page club reste une liste simple
    if demande not in ("H", "D"):
        raise AjoutRefuse("Choisissez Hommes ou Dames")
    if comp["genre"] in ("H", "D") and demande != comp["genre"]:
        raise AjoutRefuse("Cette compétition est réservée aux "
                          + ("Hommes" if comp["genre"] == "H" else "Dames"))
    return demande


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
        section = _texte(data.get("section")) or SECTION_DEFAUT
    except SaisieInvalide as e:
        raise AjoutRefuse(str(e))
    if not cle(nom) or not cle(prenom):
        raise AjoutRefuse("Nom et prénom sont obligatoires")
    if data.get("presence", "attente") not in PRESENCES:
        raise AjoutRefuse("Participation invalide")
    present = PRESENCES[data.get("presence", "attente")]
    genre = _genre(conn, comp, data.get("genre"))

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
