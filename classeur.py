"""classeur.py — Écriture Excel sûre : un texte saisi reste du texte."""
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE


def ajouter_ligne(ws, valeurs):
    """Comme ws.append, sans caractère interdit (l'export échouerait) ni formule
    (un nom commençant par « = » serait exécuté par Excel)."""
    ws.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in valeurs])
    for c in ws[ws.max_row]:
        if c.data_type == "f":
            c.data_type = "s"
