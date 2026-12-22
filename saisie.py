"""saisie.py — Règles communes aux réponses des clubs et aux corrections du secrétariat."""
import re

from archives import parse_date
from arbitrage import NIVEAUX_ARBITRE
from horloge import aujourdhui

MAX_ARBITRES = 20
MAX_TEXTE = 100
_INVISIBLES = re.compile(r"[\x00-\x1f\x7f]+")


class SaisieInvalide(ValueError):
    pass


def limite_depassee(date_limite, today=None):
    """Vrai à partir du lendemain de la date limite (Clément, 2026-12-22 : la page
    du club passe en lecture seule). Date absente ou non reconnue : jamais close."""
    d = parse_date(date_limite)
    return d is not None and (today or aujourdhui()) > d


def version(conf):
    """Change à chaque enregistrement : repère une page ouverte avant une modification."""
    return "|".join(str(conf[k] or "") for k in ("statut", "date_confirmation", "date_correction"))


def _texte(v):
    if v is None:
        return ""
    if not isinstance(v, str):
        raise SaisieInvalide("Saisie invalide")
    v = " ".join(_INVISIBLES.sub(" ", v).split())
    if len(v) > MAX_TEXTE:
        raise SaisieInvalide(f"Texte trop long ({MAX_TEXTE} caractères maximum)")
    return v


def valider(participations, arbitres):
    """Contrôle et nettoie une saisie. Retourne (participations, arbitres)."""
    if not all(isinstance(l, list) and all(isinstance(x, dict) for x in l)
               for l in (participations, arbitres)):
        raise SaisieInvalide("Saisie invalide")
    ps, vus = [], set()
    for p in participations:
        qid = p.get("qualifie_id")
        if type(qid) is not int:
            raise SaisieInvalide("Tireur invalide")
        if qid in vus:
            raise SaisieInvalide("Le même tireur est envoyé deux fois")
        vus.add(qid)
        ps.append({"qualifie_id": qid, "present": bool(p.get("present")),
                   "taille_veste": _texte(p.get("taille_veste")) or None,
                   "categorie_age": _texte(p.get("categorie_age")) or None})
    if len(arbitres) > MAX_ARBITRES:
        raise SaisieInvalide(f"Trop d'arbitres ({MAX_ARBITRES} maximum)")
    arbs = []
    for a in arbitres:
        if a.get("niveau") not in NIVEAUX_ARBITRE:
            raise SaisieInvalide(f"Niveau d'arbitre invalide : {a.get('niveau')!r}")
        propre = {k: _texte(a.get(k)) for k in ("nom", "prenom", "club")}
        if not all(propre.values()):
            raise SaisieInvalide("Nom, prénom et club sont obligatoires pour chaque arbitre")
        arbs.append({**propre, "niveau": a["niveau"]})
    return ps, arbs
