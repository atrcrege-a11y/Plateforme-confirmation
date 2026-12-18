"""
champs.py — Champs de saisie par tireur selon la catégorie de compétition.

Le front (confirmation.html) est générique : il rend une colonne par champ
renvoyé ici. Permet de couvrir M15 / Vétérans / Individuels / M17-M20-Sénior
avec un seul moteur.

  - Fête des Jeunes (M15) -> taille de veste (règle confirmée par Clément
    le 2026-12-18 : la veste ne concerne QUE la Fête des Jeunes)
  - Vétérans (V1..V4) -> catégorie d'âge (V1-V2 / V3-V4)
  - autres         -> aucun champ (présence seule)
"""
import unicodedata

VESTE = {
    "key": "taille_veste", "label": "Veste", "type": "select",
    "options": ["T8", "T10", "T12", "T14", "S", "M", "L", "XL"],
    "required": True,
}
CAT_AGE = {
    "key": "categorie_age", "label": "Catégorie", "type": "select",
    "options": ["V1-V2", "V3-V4"],
    "required": True,
}

_VETERANS = {"V1", "V2", "V3", "V4", "VETERANS", "VÉTÉRANS"}


def est_fete_des_jeunes(nom):
    """Nom de compétition SelecGE : « Fete des Jeunes ... », « Fête des jeunes ... », « FDJ ... »."""
    n = "".join(c for c in unicodedata.normalize("NFD", (nom or "").lower())
                if unicodedata.category(c) != "Mn")
    return "fete des jeunes" in n or "fdj" in n.split()


def champs_tireur(categorie, nom=None):
    """Champs à saisir pour un tireur selon la catégorie et le nom de la compétition."""
    cat = (categorie or "").strip().upper()
    if cat.startswith("M15"):
        return [VESTE] if est_fete_des_jeunes(nom) else []
    if cat in _VETERANS or cat.startswith("VETERAN") or cat.startswith("VÉTÉRAN"):
        return [CAT_AGE]
    return []
