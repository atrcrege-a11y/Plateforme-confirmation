"""import_selecge.py — Receveur d'une palette SelecGE (logique pure, testable).

Contrat d'entrée (1 compétition par appel, cas INDIVIDUEL) :

    {
      "competition": {
        "nom": str,                 # obligatoire (meta.competition)
        "categorie": str,           # meta.cat_id (M15, Senior, V1...)
        "format": "individuel",     # défaut 'individuel'
        "arme": str|None,           # ex 'sabre'
        "genre": str|None,          # 'HD' (Hommes+Dames fusionnés), 'H' ou 'D'
        "date": str|None,
        "lieu": str|None,
        "date_limite": str|None,    # meta.date_limite_retour
        "arbitres_requis": 0|1,
        "type_arbitrage": "none|standard|master",
        "seuil1": int, "seuil2": int,
        "source_arbitres": str
      },
      "qualifies": [
        {"nom": str, "prenom": str, "club": str,
         "section": str|None, "rang": int|None, "equipe": str|None,
         "genre": "H"|"D"|None}
      ]
    }

Idempotent : un ré-envoi de la même palette met à jour, ne crée pas de doublon.
Les confirmations déjà saisies par les clubs sont préservées (statut non réinitialisé).

Un tireur absent d'un ré-import n'est pas supprimé : il est marqué
(`qualifie.absent_import`) et le secrétariat le retire ou le garde depuis le
tableau de bord (reprise.py).
"""
import os
import secrets

from horloge import horodatage

FORMATS = ("individuel", "equipe")
TYPES_ARBITRAGE = ("none", "standard", "master")

# Arme canonique : label minuscule. Accepte lettres (E/F/S) et labels.
_ARME_CANON = {
    "e": "epee", "f": "fleuret", "s": "sabre",
    "epee": "epee", "épée": "epee", "épee": "epee", "epée": "epee",
    "fleuret": "fleuret", "sabre": "sabre",
    # Sabre laser (Clément, 2026-12-18) : plusieurs graphies acceptées
    "sl": "sabre_laser", "sabre laser": "sabre_laser", "sabre_laser": "sabre_laser",
    "sabre-laser": "sabre_laser", "laser": "sabre_laser",
}

def _canon_arme(a):
    if not a:
        return a
    k = str(a).strip().lower()
    return _ARME_CANON.get(k, k)


def _placeholder_email(nom_club):
    """Email club de remplacement tant que le mapping réel n'est pas fourni."""
    return os.environ.get("CLUB_EMAIL_PLACEHOLDER", "atrcrege@gmail.com")


def _val(d, *keys, default=None):
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return default


def _upsert_competition(conn, c):
    nom = (c.get("nom") or "").strip()
    if not nom:
        raise ValueError("competition.nom manquant")
    fmt = c.get("format") or "individuel"
    if fmt not in FORMATS:
        raise ValueError(f"format invalide : {fmt!r}")
    type_arb = c.get("type_arbitrage") or "none"
    if type_arb not in TYPES_ARBITRAGE:
        raise ValueError(f"type_arbitrage invalide : {type_arb!r}")

    categorie = c.get("categorie") or ""
    date = c.get("date")
    champs = dict(
        nom=nom, categorie=categorie, format=fmt,
        arme=_canon_arme(c.get("arme")) or None, genre=c.get("genre"), date=date,
        lieu=c.get("lieu"), date_limite=c.get("date_limite"),
        arbitres_requis=1 if c.get("arbitres_requis") else 0,
        type_arbitrage=type_arb,
        seuil1=int(c.get("seuil1", 4)), seuil2=int(c.get("seuil2", 9)),
        source_arbitres=c.get("source_arbitres") or "aucun",
    )

    # Rappel quotas et critères (texte libre) transmis par SelecGE (Clément, 2026-12-18).
    # Absent ou vide : on garde le texte déjà en base (saisi au tableau de bord).
    rappel = str(_val(c, "rappel", "rappel_quotas", default="") or "").strip()[:4000] or None

    # Clé naturelle : (nom, categorie, format, date, arme). L'arme en fait partie :
    # « 1/4 Finale » M15 sabre et épée le même jour sont deux compétitions
    # (Clément, 2026-12-22). Une ancienne ligne sans arme est reprise par le 1er
    # envoi qui en porte une ; un envoi sans arme n'est rattaché que s'il n'y a
    # qu'une compétition possible.
    memes = conn.execute(
        "SELECT id, arme FROM competition WHERE nom=? AND categorie=? AND format=? "
        "AND IFNULL(date,'')=IFNULL(?,'') ORDER BY id",
        (nom, categorie, fmt, date),
    ).fetchall()
    arme = champs["arme"]
    row = next((r for r in memes if (_canon_arme(r["arme"]) or None) == arme), None)
    if row is None and arme:
        row = next((r for r in memes if not r["arme"]), None)
    elif row is None and len(memes) == 1:
        row = memes[0]
        champs["arme"] = row["arme"]  # on garde l'arme déjà connue
    elif row is None and memes:
        raise ValueError("competition.arme manquante : plusieurs armes existent "
                         f"déjà pour « {nom} » à cette date")
    if row:
        comp_id = row["id"]
        if rappel:  # rappel envoyé par SelecGE : remplace le texte en place
            conn.execute("UPDATE competition SET rappel=? WHERE id=?", (rappel, comp_id))
        conn.execute(
            # Ré-import d'une compétition archivée = elle redevient active.
            "UPDATE competition SET arme=?, genre=?, lieu=?, date_limite=?, "
            "arbitres_requis=?, type_arbitrage=?, seuil1=?, seuil2=?, source_arbitres=?, "
            "archivee=0, date_archivage=NULL "
            "WHERE id=?",
            (champs["arme"], champs["genre"], champs["lieu"], champs["date_limite"],
             champs["arbitres_requis"], champs["type_arbitrage"], champs["seuil1"],
             champs["seuil2"], champs["source_arbitres"], comp_id),
        )
        return comp_id, False
    cur = conn.execute(
        "INSERT INTO competition"
        "(nom,categorie,format,arme,genre,date,lieu,date_limite,"
        " arbitres_requis,type_arbitrage,seuil1,seuil2,source_arbitres,rappel)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (champs["nom"], champs["categorie"], champs["format"], champs["arme"],
         champs["genre"], champs["date"], champs["lieu"], champs["date_limite"],
         champs["arbitres_requis"], champs["type_arbitrage"], champs["seuil1"],
         champs["seuil2"], champs["source_arbitres"], rappel),
    )
    return cur.lastrowid, True


def _club_id(conn, nom_club, cache, stats):
    """Retourne l'id du club (match par nom), le crée avec email placeholder sinon."""
    nom = (nom_club or "").strip() or "Club inconnu"
    if nom in cache:
        return cache[nom]
    row = conn.execute("SELECT id FROM club WHERE nom=?", (nom,)).fetchone()
    if row is None:  # même club, graphie différente (accents, points, casse)
        from clubs import cle
        k = cle(nom)
        row = next((r for r in conn.execute("SELECT id, nom FROM club") if cle(r["nom"]) == k), None)
        if row is None:  # club renommé sur la page Clubs : SelecGE garde l'ancien nom
            row = conn.execute("SELECT club_id AS id FROM club_alias WHERE cle=?", (k,)).fetchone()
    if row:
        cache[nom] = row["id"]
        return row["id"]
    cur = conn.execute(
        "INSERT INTO club(nom, code_ffe, email) VALUES (?,?,?)",
        (nom, None, _placeholder_email(nom)),
    )
    cache[nom] = cur.lastrowid
    stats["clubs_crees"] += 1
    return cur.lastrowid


def _upsert_qualifie(conn, comp_id, club_id, q, stats):
    """Crée ou met à jour un tireur. Retourne son id."""
    from clubs import cle
    nom = (q.get("nom") or "").strip()
    prenom = (q.get("prenom") or "").strip()
    rang = q.get("rang")
    rang = int(rang) if rang not in (None, "") else None
    section = q.get("section")
    equipe = q.get("equipe")
    genre = q.get("genre")  # 'H' | 'D' | None (onglets H/D)
    rang_label = q.get("rang_label")  # 'CL NAT 24' / 'CL GE 3' (préfixe conservé)
    # Le genre fait partie de l'identité : un club peut avoir « STRASBOURG 1 »
    # en Hommes ET en Dames (noms d'équipes FFE). Sans lui, l'équipe Dames
    # écrasait l'équipe Hommes. Une ligne ancienne sans genre reste reprise.
    # À défaut d'orthographe identique, accents, casse et tirets sont ignorés :
    # « Leo » corrigé en « Léo » reste le même tireur et garde sa réponse.
    memes = conn.execute(
        "SELECT id, nom, prenom FROM qualifie WHERE competition_id=? AND club_id=?"
        " AND (? IS NULL OR genre IS ? OR genre IS NULL) ORDER BY genre IS NULL, id",
        (comp_id, club_id, genre, genre),
    ).fetchall()
    row = (next((r for r in memes if (r["nom"], r["prenom"]) == (nom, prenom)), None)
           or next((r for r in memes
                    if cle(nom) and (cle(r["nom"]), cle(r["prenom"])) == (cle(nom), cle(prenom))), None))
    if row:
        conn.execute(
            "UPDATE qualifie SET nom=?, prenom=?, section=?, equipe=?, rang=?, rang_label=?,"
            " genre=?, absent_import=NULL, ajoute_par=NULL, ajoute_le=NULL WHERE id=?",
            (nom, prenom, section, equipe, rang, rang_label, genre, row["id"]),
        )
        stats["qualifies_maj"] += 1
        return row["id"]
    else:
        cur = conn.execute(
            "INSERT INTO qualifie(competition_id,club_id,nom,prenom,section,equipe,rang,rang_label,genre)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (comp_id, club_id, nom, prenom, section, equipe, rang, rang_label, genre),
        )
        stats["qualifies_crees"] += 1
        return cur.lastrowid


def marquer_absents(conn, comp_id, recus, genres):
    """Marque les tireurs absents du dernier envoi. Retourne le nombre d'absents.

    `genres` : genres couverts par l'envoi (None = tous). Un envoi « Dames » seul
    ne dit rien des Hommes déjà en ligne. Les tireurs ajoutés par le secrétariat
    ne viennent pas de SelecGE : jamais marqués.
    """
    if not recus:  # envoi vide : on ne conclut rien
        return 0
    n = 0
    quand = horodatage()
    for r in conn.execute("SELECT id, genre FROM qualifie WHERE competition_id=? AND ajoute_par IS NULL",
                          (comp_id,)).fetchall():
        if r["id"] in recus or (genres and r["genre"] and r["genre"] not in genres):
            continue
        conn.execute("UPDATE qualifie SET absent_import=? WHERE id=?", (quand, r["id"]))
        n += 1
    return n


def _ensure_confirmation(conn, comp_id, club_id, stats):
    """1 confirmation par (compétition, club). Préserve le statut existant."""
    row = conn.execute(
        "SELECT id FROM confirmation WHERE competition_id=? AND club_id=?",
        (comp_id, club_id),
    ).fetchone()
    if row:
        return
    token = secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO confirmation(competition_id, club_id, token, cree_le) VALUES (?,?,?,?)",
        (comp_id, club_id, token, horodatage()),
    )
    stats["confirmations_creees"] += 1


def importer(conn, payload):
    """Importe une palette. Retourne un résumé. Commit géré par l'appelant."""
    if not isinstance(payload, dict):
        raise ValueError("payload doit être un objet JSON")
    comp = payload.get("competition") or {}
    qualifies = payload.get("qualifies") or []

    stats = {
        "clubs_crees": 0, "qualifies_crees": 0, "qualifies_maj": 0,
        "confirmations_creees": 0,
    }
    comp_id, comp_cree = _upsert_competition(conn, comp)

    club_cache = {}
    clubs_vus, recus = set(), set()
    for q in qualifies:
        club_id = _club_id(conn, q.get("club"), club_cache, stats)
        recus.add(_upsert_qualifie(conn, comp_id, club_id, q, stats))
        clubs_vus.add(club_id)

    genres = {q.get("genre") for q in qualifies}
    if comp.get("genre") == "HD" or None in genres:
        genres = None
    stats["qualifies_absents"] = marquer_absents(conn, comp_id, recus, genres)

    from ajouts import suivre_sections
    suivre_sections(conn, comp_id)

    for club_id in clubs_vus:
        _ensure_confirmation(conn, comp_id, club_id, stats)

    # Armes du club (page Clubs) : complétées à chaque import, jamais retirées
    arme = conn.execute("SELECT arme FROM competition WHERE id=?", (comp_id,)).fetchone()["arme"]
    if arme:
        for club_id in clubs_vus:
            conn.execute("INSERT OR IGNORE INTO club_arme(club_id, arme) VALUES (?,?)",
                         (club_id, arme))

    return {
        "competition_id": comp_id,
        "competition_creee": comp_cree,
        "qualifies_recus": len(qualifies),
        "clubs": len(clubs_vus),
        **stats,
    }
