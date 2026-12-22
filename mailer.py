"""mailer.py — Notifications email (secrétariat + clubs). Best-effort."""
import datetime
import os
import re
import smtplib
import ssl
from email.message import EmailMessage

ADRESSE_MANQUANTE = "adresse du club à renseigner (page Clubs)"
RECIPIENTS_DEFAUT = "atrcrege@gmail.com,thomas.ducourant@gmail.com"


def lien_dashboard():
    """Adresse du tableau de bord secrétariat (BASE_URL + /dashboard)."""
    base = os.environ.get("BASE_URL", "http://127.0.0.1:5002").rstrip("/")
    return f"{base}/dashboard"


def _recipients():
    raw = os.environ.get("NOTIF_RECIPIENTS", RECIPIENTS_DEFAUT)
    return [a.strip() for a in raw.split(",") if a.strip()]


def _date_fr(valeur):
    """Formate une date ISO 'AAAA-MM-JJ' (ou 'AAAA-MM-JJTHH:MM') au format
    français 'JJ/MM/AAAA'. Laisse la valeur inchangée si non reconnue
    (ex. déjà '13/06/2026' venant de SelecGE) ; '' si vide."""
    s = str(valeur or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else s


def _ligne_tireur(t):
    base = f"{t.get('prenom', '')} {t.get('nom', '')}".strip()
    if t.get("taille_veste"):
        return f"- {base} — veste {t['taille_veste']}"
    if t.get("categorie_age"):
        return f"- {base} — {t['categorie_age']}"
    return f"- {base}"


_GENRES = (("H", "Garçons"), ("D", "Filles"))


def _blocs_genre(tireurs):
    """[(titre, tireurs)] : Garçons puis Filles (choix Clément, 2026-12-18).
    Sans genre connu : un seul bloc sans titre (rétro-compatible)."""
    if not any(t.get("genre") in ("H", "D") for t in tireurs):
        return [(None, list(tireurs))]
    blocs = [(titre, [t for t in tireurs if t.get("genre") == g]) for g, titre in _GENRES]
    autres = [t for t in tireurs if t.get("genre") not in ("H", "D")]
    if autres:
        blocs.append(("Autres", autres))
    return [(titre, ts) for titre, ts in blocs if ts]


def construire_message(competition_nom, club_nom, tireurs, arbitres, modification=False):
    presents = [t for t in tireurs if t.get("present")]
    absents = [t for t in tireurs if t.get("present") is not None and not t.get("present")]
    sans_rep = [t for t in tireurs if t.get("present") is None]
    libelle = "Modification" if modification else "Confirmation"
    verbe = "a MODIFIÉ" if modification else "a confirmé"
    sujet = f"[{libelle} LREGE] {club_nom} — {competition_nom}"
    lignes = [
        f"Le club « {club_nom} » {verbe} sa participation.",
        "",
        f"Compétition : {competition_nom}",
        "",
        f"Tireurs confirmés ({len(presents)}) :",
    ]
    lignes += [_ligne_tireur(t) for t in presents] or ["- (aucun)"]
    if absents:
        lignes += ["", f"Tireurs désistés ({len(absents)}) :"]
        lignes += [f"- {(a.get('prenom', '') + ' ' + a.get('nom', '')).strip()}"
                   for a in absents]
    if sans_rep:
        lignes += ["", f"Tireurs sans réponse ({len(sans_rep)}) :"]
        lignes += [f"- {(a.get('prenom', '') + ' ' + a.get('nom', '')).strip()}"
                   for a in sans_rep]
    lignes += ["", f"Arbitres ({len(arbitres)}) :"]
    lignes += [f"- {(a.get('prenom', '') + ' ' + a.get('nom', '')).strip()}"
               f" ({a.get('club', '')}, {a.get('niveau', '')})"
               for a in arbitres] or ["- (aucun)"]
    lignes += ["", f"Voir sur la plateforme : {lien_dashboard()}",
               "", "— Plateforme de confirmation LREGE"]
    return sujet, "\n".join(lignes)


# --- Version HTML : récap visuel par club (reproduit le détail du dashboard) ---

def _esc(s):
    s = "" if s is None else str(s)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _badge(texte, bg, fg):
    return (f'<span style="display:inline-block;font-size:12px;padding:3px 10px;'
            f'border-radius:8px;background:{bg};color:{fg}">{texte}</span>')


def _rappel_html(rappel):
    """Encadré « Rappel quotas et critères » (texte libre saisi par compétition)."""
    if not (rappel or "").strip():
        return ""
    return ('<div style="margin:14px 0 0;padding:10px 12px;border-radius:9px;background:#eef3fc;'
            'border:1px solid #c9d8f5;color:#1f2328;font-size:13px">'
            '<b>Rappel quotas et critères</b><br>'
            f'<span style="white-space:pre-wrap">{_esc(rappel.strip())}</span></div>')


def _rappel_texte(rappel):
    if not (rappel or "").strip():
        return []
    return ["", "Rappel quotas et critères :", rappel.strip()]


# Gmail encapsule parfois les liens (« Avertissement de redirection ») : rassurer le club
NOTE_REDIRECTION = ("Si une page Google « Avertissement de redirection » s'affiche, pas "
                    "d'inquiétude : cliquez sur le lien atrcrege.pythonanywhere.com proposé, "
                    "c'est bien la plateforme de la Ligue.")


def _bouton(lien, texte):
    """Lien cliquable (texte) plutôt que l'adresse en clair."""
    return (f'<p style="margin:14px 0 0"><a href="{_esc(lien)}" style="display:inline-block;'
            f'padding:9px 16px;border-radius:9px;background:#1f4fd1;color:#fff;'
            f'text-decoration:none;font-weight:600">{_esc(texte)}</a></p>'
            f'<p style="margin:6px 0 0;color:#5f6b76;font-size:12px">{_esc(NOTE_REDIRECTION)}</p>')


def construire_message_html(competition_nom, club_nom, tireurs, arbitres,
                            intro=None, badge_texte="Confirmé", lien=None, rappel=None,
                            lien_texte="Modifier mes tireurs ici"):
    OK_BG, OK = "#e9f5ee", "#2f7d4f"
    KO_BG, KO = "#f6e4e3", "#b3261e"
    WARN_BG, WARN = "#fdf1d8", "#8a5a00"
    TXT, MUT, BORD = "#1f2328", "#5f6b76", "#e0ddd5"
    presents = [t for t in tireurs if t.get("present")]
    sans_rep = [t for t in tireurs if t.get("present") is None]
    TH = (f"text-align:left;padding:6px 8px;color:{MUT};"
          f"font-weight:600;font-size:12px")
    TD = f"padding:6px 8px;border-top:1px solid {BORD};font-size:14px"

    def _table(ts):
        lignes = []
        for t in ts:
            nom = f"{_esc(t.get('nom', ''))} {_esc(t.get('prenom', ''))}".strip()
            sec = _esc(t.get("equipe") or t.get("section") or "—")
            if t.get("present") is None:
                pres = _badge("Sans réponse", WARN_BG, WARN)
            else:
                pres = (_badge("Confirmé", OK_BG, OK) if t.get("present")
                        else _badge("Désisté", KO_BG, KO))
            veste = _esc(t.get("taille_veste") or "—")
            lignes.append(
                f'<tr><td style="{TD}">{nom}</td>'
                f'<td style="{TD};color:{MUT}">{sec}</td>'
                f'<td style="{TD}">{pres}</td>'
                f'<td style="{TD}">{veste}</td></tr>')
        return (
            f'<table style="width:100%;border-collapse:collapse;margin-top:6px;table-layout:fixed">'
            f'<thead><tr><th style="{TH};width:34%">Tireur</th>'
            f'<th style="{TH};width:30%">Équipe / section</th>'
            f'<th style="{TH};width:22%">Participation</th>'
            f'<th style="{TH};width:14%">Veste</th></tr></thead>'
            f'<tbody>{"".join(lignes)}</tbody></table>')

    table = ""
    for titre, ts in _blocs_genre(tireurs):
        if titre:
            nb_ok = sum(1 for t in ts if t.get("present"))
            table += (f'<p style="margin:16px 0 0;font-weight:600;font-size:15px;color:{TXT}">'
                      f'{titre} <span style="font-weight:400;color:{MUT};font-size:13px">'
                      f'({nb_ok}/{len(ts)} confirmés)</span></p>')
        table += _table(ts)

    arb = ""
    if arbitres:
        items = "".join(
            f'<li>{_esc(a.get("prenom", ""))} {_esc(a.get("nom", ""))} '
            f'({_esc(a.get("club", ""))}, {_esc(a.get("niveau", ""))})</li>'
            for a in arbitres)
        arb = (f'<p style="margin:12px 0 4px;font-weight:600;font-size:13px;color:{TXT}">'
               f'Arbitres ({len(arbitres)})</p>'
               f'<ul style="margin:0;padding-left:18px;font-size:13px;color:{TXT}">'
               f'{items}</ul>')

    intro_html = (f'<p style="margin:8px 0 0;color:{TXT};font-size:14px">{_esc(intro)}</p>'
                  if intro else '')
    alerte = ""
    if sans_rep:
        noms = ", ".join(f"{_esc(t.get('prenom', ''))} {_esc(t.get('nom', ''))}".strip()
                         for t in sans_rep)
        alerte = (f'<div style="margin:12px 0 0;padding:10px 12px;border-radius:9px;'
                  f'background:{WARN_BG};border:1px solid #f0c36d;color:{WARN};font-size:14px">'
                  f'<b>&#9888; {len(sans_rep)} tireur(s) sans réponse</b> : {noms}.<br>'
                  f'À confirmer ou désister avant la date limite.</div>')

    return (
        f'<div style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;'
        f'color:{TXT};background:#f4f4f2;padding:16px">'
        f'<div style="max-width:640px;margin:0 auto;border:1px solid {BORD};'
        f'border-radius:12px;padding:16px 20px;background:#fff">'
        f'<h2 style="font-size:17px;font-weight:600;margin:0 0 2px">'
        f'{_esc(club_nom)} &nbsp; {_badge(_esc(badge_texte), OK_BG, OK)}</h2>'
        f'<p style="margin:2px 0 0;color:{MUT};font-size:13px">{_esc(competition_nom)}</p>'
        f'<p style="margin:6px 0 0;color:{MUT};font-size:13px">'
        f'<b style="color:{TXT}">{len(presents)}/{len(tireurs)}</b> confirmés'
        f' · <b style="color:{TXT}">{len(arbitres)}</b> arbitre(s)</p>'
        f'{intro_html}{alerte}'
        f'{table}{arb}{_rappel_html(rappel)}'
        f'{_bouton(lien, lien_texte) if lien else ""}'
        f'<p style="margin:14px 0 0;color:{MUT};font-size:12px">'
        f'— Plateforme de confirmation LREGE</p>'
        f'</div></div>')


def _phrase_rappel(competition_nom, manquants):
    if manquants:  # réponse partielle
        return (f"Votre réponse pour « {competition_nom} » est bien enregistrée, mais "
                "certains tireurs sont encore sans réponse.")
    return (f"La participation de votre club à « {competition_nom} » n'est pas encore "
            "confirmée.")


def _listes_manquants(competition_nom, manquants, autres):
    """[(titre, noms)] : tireurs sans réponse des sélections répondues en partie."""
    items = [(competition_nom, manquants)] + [(a["competition_nom"], a.get("manquants"))
                                              for a in autres or []]
    return [("Tireurs sans réponse" + (f" — {nom}" if autres else ""), noms)
            for nom, noms in items if noms]


def construire_rappel(club_nom, competition_nom, date_limite, jours_restants, lien,
                      rappel=None, autres=None, manquants=None):
    sujet = f"[Rappel LREGE] Confirmation attendue — {_titre(competition_nom, autres)}"
    listes = []
    for titre, noms in _listes_manquants(competition_nom, manquants, autres):
        listes += ["", f"{titre} :"] + [f"- {n}" for n in noms]
    corps = (
        f"Bonjour {club_nom},\n\n"
        f"{_phrase_rappel(competition_nom, manquants)}\n\n"
        f"Date limite : {_date_fr(date_limite)} (J-{jours_restants}).\n"
        f"Confirmez via votre lien : {lien}\n{NOTE_REDIRECTION}\n"
        + "\n".join(listes + _autres_texte(competition_nom, date_limite, autres)
                     + _rappels_texte(rappel, autres)) +
        f"\n\n— Plateforme de confirmation LREGE"
    )
    return sujet, corps


def construire_rappel_html(club_nom, competition_nom, date_limite, jours_restants, lien,
                           rappel=None, autres=None, manquants=None):
    listes = "".join(
        f'<p style="margin:12px 0 4px"><b>{_esc(titre)}</b></p>'
        f'<ul style="margin:0;padding-left:20px">{"".join(f"<li>{_esc(n)}</li>" for n in noms)}</ul>'
        for titre, noms in _listes_manquants(competition_nom, manquants, autres))
    return (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;color:#1f2328">'
        f'<p>Bonjour {_esc(club_nom)},</p>'
        f'<p>{_esc(_phrase_rappel(competition_nom, manquants))}</p>'
        f'<p>Date limite : {_esc(_date_fr(date_limite))} (J-{jours_restants}).</p>'
        f'{listes}{_autres_html(competition_nom, date_limite, autres)}'
        f'{_bouton(lien, "Je valide mes tireurs ici")}{_rappels_html(rappel, autres)}'
        '<p style="color:#5f6b76;font-size:12px">— Plateforme de confirmation LREGE</p></div>')


def _liste_selections(competition_nom, date_limite, autres):
    """Sélections du même événement réunies sur une seule page (option 2)."""
    items = [{"competition_nom": competition_nom, "date_limite": date_limite}] + list(autres or [])
    return [(i["competition_nom"],
             f" (date limite : {_date_fr(i['date_limite'])})" if i.get("date_limite") else "")
            for i in items]


def _autres_texte(competition_nom, date_limite, autres):
    if not autres:
        return []
    return (["", "Ce lien regroupe toutes les sélections de votre club pour cet événement :"]
            + [f"  • {nom}{lim}" for nom, lim in _liste_selections(competition_nom, date_limite, autres)])


def _autres_html(competition_nom, date_limite, autres):
    if not autres:
        return ""
    lis = "".join(f"<li>{_esc(nom)}{_esc(lim)}</li>"
                  for nom, lim in _liste_selections(competition_nom, date_limite, autres))
    return ('<p style="margin:12px 0 4px">Ce lien regroupe toutes les sélections de votre club '
            f'pour cet événement :</p><ul style="margin:0;padding-left:20px">{lis}</ul>')


def _titre(competition_nom, autres):
    return " + ".join([competition_nom] + [a["competition_nom"] for a in autres or []])


def _rappels_texte(rappel, autres):
    lignes = _rappel_texte(rappel)
    for a in autres or []:
        if (a.get("rappel") or "").strip():
            lignes += ["", f"Rappel quotas et critères — {a['competition_nom']} :", a["rappel"].strip()]
    return lignes


def _rappels_html(rappel, autres):
    return _rappel_html(rappel) + "".join(_rappel_html(a.get("rappel")) for a in autres or [])


def construire_invitation(club_nom, competition_nom, date_limite, lien, rappel=None,
                          autres=None):
    """Envoi du lien au club depuis le tableau de bord (premier envoi ou renvoi).

    `autres` : compétitions liées du même événement (evenement.py), chacune
    {competition_nom, date_limite, rappel}. Le lien ouvre une seule page qui
    les regroupe (Clément, 2026-12-21, option 2).
    """
    sujet = f"[LREGE] Confirmez vos tireurs — {_titre(competition_nom, autres)}"
    limite = f"Date limite : {_date_fr(date_limite)}.\n" if date_limite and not autres else ""
    intro = (f"La sélection « {competition_nom} » est en ligne." if not autres
             else "Les sélections de votre club pour cet événement sont en ligne.")
    corps = (
        f"Bonjour {club_nom},\n\n"
        f"{intro} Merci d'indiquer pour chacun "
        f"de vos tireurs qualifiés s'il participe ou non.\n"
        + "\n".join(_autres_texte(competition_nom, date_limite, autres)) + "\n\n"
        f"{limite}"
        f"Je valide mes tireurs ici : {lien}\n{NOTE_REDIRECTION}\n"
        + "\n".join(_rappels_texte(rappel, autres)) +
        f"\n\n— Plateforme de confirmation LREGE"
    )
    return sujet, corps


def construire_invitation_html(club_nom, competition_nom, date_limite, lien, rappel=None,
                               autres=None):
    limite = (f'<p>Date limite : {_esc(_date_fr(date_limite))}.</p>'
              if date_limite and not autres else "")
    intro = (f"La sélection « {_esc(competition_nom)} » est en ligne." if not autres
             else "Les sélections de votre club pour cet événement sont en ligne.")
    return (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;color:#1f2328">'
        f'<p>Bonjour {_esc(club_nom)},</p>'
        f'<p>{intro} Merci d\'indiquer pour '
        f'chacun de vos tireurs qualifiés s\'il participe ou non.</p>'
        f'{_autres_html(competition_nom, date_limite, autres)}'
        f'{limite}{_bouton(lien, "Je valide mes tireurs ici")}{_rappels_html(rappel, autres)}'
        '<p style="color:#5f6b76;font-size:12px">— Plateforme de confirmation LREGE</p></div>')


def construire_accuse_club(competition_nom, club_nom, tireurs, arbitres, modification=False,
                           lien=None, rappel=None):
    """Accusé envoyé AU CLUB après validation/modification, avec le détail confirmé."""
    if modification:
        sujet = f"[LREGE] Sélection mise à jour — {competition_nom}"
        phrase = f"Votre sélection pour « {competition_nom} » a bien été mise à jour. Merci !"
    else:
        sujet = f"[LREGE] Confirmation enregistrée — {competition_nom}"
        phrase = f"Votre confirmation pour « {competition_nom} » a bien été enregistrée. Merci !"
    lignes = [
        f"Bonjour {club_nom},",
        "",
        phrase,
        "",
        "Récapitulatif de ce que vous avez validé :",
    ]
    for titre, ts in _blocs_genre(tireurs):
        presents = [t for t in ts if t.get("present")]
        absents = [t for t in ts if t.get("present") is not None and not t.get("present")]
        sans_rep = [t for t in ts if t.get("present") is None]
        if titre:
            lignes += ["", f"===== {titre.upper()} ====="]
        lignes += ["", f"Confirmés ({len(presents)}) :"]
        lignes += [_ligne_tireur(t) for t in presents] or ["- (aucun)"]
        if absents:
            lignes += ["", f"Désistés ({len(absents)}) :"]
            lignes += [f"- {(a.get('prenom', '') + ' ' + a.get('nom', '')).strip()}"
                       for a in absents]
        if sans_rep:
            lignes += ["", f"⚠ Sans réponse ({len(sans_rep)}), à confirmer ou désister avant la date limite :"]
            lignes += [f"- {(a.get('prenom', '') + ' ' + a.get('nom', '')).strip()}"
                       for a in sans_rep]
    lignes += ["", f"Arbitres ({len(arbitres)}) :"]
    lignes += [f"- {(a.get('prenom', '') + ' ' + a.get('nom', '')).strip()}"
               f" ({a.get('club', '')}, {a.get('niveau', '')})"
               for a in arbitres] or ["- (aucun)"]
    lignes += _rappel_texte(rappel)
    if lien:
        lignes += ["", f"Pour modifier vos tireurs avant la date limite : {lien}", NOTE_REDIRECTION]
    lignes += ["", "Une erreur ? Contactez le secrétariat avant la date limite.",
               "", "— Plateforme de confirmation LREGE"]
    return sujet, "\n".join(lignes)


def construire_creation_selection(comp, resume):
    """Notification au secrétariat : une nouvelle sélection a été importée."""
    nom = comp.get("nom", "")
    sujet = f"[LREGE] Nouvelle sélection en ligne — {nom}"
    lignes = [
        "Une nouvelle sélection vient d'être publiée sur la plateforme de confirmation.",
        "",
        f"Compétition : {nom}",
        f"Catégorie : {comp.get('categorie', '—')} · Format : {comp.get('format', '—')}"
        f" · Arme : {comp.get('arme', '—')} · Genre : {comp.get('genre', '—')}",
        f"Date limite de confirmation : {_date_fr(comp.get('date_limite')) or '—'}",
        "",
        f"Clubs concernés : {resume.get('clubs', 0)}",
        f"Qualifiés / équipes importés : {resume.get('qualifies_recus', 0)}",
        "",
        "Les clubs vont pouvoir confirmer leur participation via leur lien.",
        "",
        f"Voir sur la plateforme : {lien_dashboard()}",
        "",
        "— Plateforme de confirmation LREGE",
    ]
    return sujet, "\n".join(lignes)


def construire_creation_selection_html(comp, resume):
    """Version HTML : mêmes informations + lien cliquable vers le tableau de bord."""
    lignes = construire_creation_selection(comp, resume)[1].split("\n")
    corps = "".join(f'<p style="margin:4px 0">{_esc(l)}</p>' if l else ""
                    for l in lignes if not l.startswith("Voir sur la plateforme")
                    and not l.startswith("— "))
    return (
        '<div style="font-family:system-ui,-apple-system,Segoe UI,sans-serif;'
        'color:#1f2328;background:#f4f4f2;padding:16px">'
        '<div style="max-width:640px;margin:0 auto;border:1px solid #e0ddd5;'
        'border-radius:12px;padding:16px 20px;background:#fff;font-size:14px">'
        f'{corps}{_bouton(lien_dashboard(), "Voir sur la plateforme")}'
        '<p style="margin:14px 0 0;color:#5f6b76;font-size:12px">'
        '— Plateforme de confirmation LREGE</p></div></div>')


def _envoyer(recipients, sujet, corps, html=None):
    resultat = {"sent": False, "dry_run": False, "recipients": recipients,
                "subject": sujet, "error": None}
    host = os.environ.get("SMTP_HOST")
    if not host:
        resultat["dry_run"] = True
        return resultat
    try:
        msg = EmailMessage()
        msg["Subject"] = sujet
        msg["From"] = os.environ.get("SMTP_FROM", "no-reply@crege.fr")
        msg["To"] = ", ".join(recipients)
        msg.set_content(corps)
        if html:
            msg.add_alternative(html, subtype="html")
        port = int(os.environ.get("SMTP_PORT", "587"))
        user = os.environ.get("SMTP_USER")
        pwd = os.environ.get("SMTP_PASSWORD")
        with smtplib.SMTP(host, port, timeout=10) as s:
            s.starttls(context=ssl.create_default_context())
            if user and pwd:
                s.login(user, pwd)
            refus = s.send_message(msg)
        resultat["sent"] = True
        if refus:  # une des adresses a été refusée, les autres ont reçu le mail
            resultat["error"] = "adresse refusée : " + ", ".join(refus)
    except Exception as e:
        resultat["error"] = str(e)
    return resultat


def noter_envoi(conn, confirmation_ids, objet, *resultats):
    """Garde l'état du dernier mail d'un club, affiché au tableau de bord en cas
    d'échec. `resultats` : (à qui, résultat de _envoyer). Un essai à blanc (SMTP
    non configuré) ne compte pas."""
    if all(r["dry_run"] for _, r in resultats):
        return
    erreurs = [f"{qui} : {r['error']}" for qui, r in resultats if r["error"]]
    quand = datetime.datetime.now().isoformat(timespec="seconds")
    conn.executemany(
        "UPDATE confirmation SET mail_objet=?, mail_le=?, mail_erreur=? WHERE id=?",
        [(objet, quand, " ; ".join(erreurs)[:500] or None, i) for i in confirmation_ids])
    conn.commit()


def notifier_confirmation(competition_nom, club_nom, tireurs, arbitres, modification=False):
    sujet, corps = construire_message(competition_nom, club_nom, tireurs, arbitres,
                                      modification=modification)
    intro = "⚠️ Sélection MODIFIÉE par le club." if modification else None
    badge = "Modifié" if modification else "Confirmé"
    html = construire_message_html(competition_nom, club_nom, tireurs, arbitres,
                                   intro=intro, badge_texte=badge,
                                   lien=lien_dashboard(),
                                   lien_texte="Voir sur la plateforme")
    return _envoyer(_recipients(), sujet, corps, html)


def _adresses(club_email):
    """club_email : une adresse, « a, b » ou une liste (mail principal + secondaire)."""
    if isinstance(club_email, (list, tuple)):
        items = club_email
    else:
        items = str(club_email or "").replace(";", ",").split(",")
    out = []
    for e in items:
        e = (e or "").strip()
        if e and e.lower() not in [x.lower() for x in out]:
            out.append(e)
    return out


def notifier_accuse_club(competition_nom, club_nom, club_email, tireurs, arbitres,
                         modification=False, lien=None, rappel=None):
    """Accusé détaillé AU CLUB après validation/modification. Best-effort.

    Sans club_email, ne tente aucun envoi (retourne un résultat 'non envoyé').
    """
    adresses = _adresses(club_email)
    if not adresses:
        return {"sent": False, "dry_run": False, "recipients": [],
                "subject": None, "error": ADRESSE_MANQUANTE}
    sujet, corps = construire_accuse_club(competition_nom, club_nom, tireurs, arbitres,
                                          modification=modification, lien=lien, rappel=rappel)
    intro = ("Votre sélection a bien été mise à jour." if modification
             else "Votre confirmation a bien été enregistrée. Merci !")
    badge = "Modifié" if modification else "Confirmé"
    html = construire_message_html(competition_nom, club_nom, tireurs, arbitres,
                                   intro=intro, badge_texte=badge, lien=lien, rappel=rappel)
    return _envoyer(adresses, sujet, corps, html)


def notifier_creation_selection(comp, resume):
    """Prévient le secrétariat (+ thomas) qu'une nouvelle sélection a été importée."""
    sujet, corps = construire_creation_selection(comp, resume)
    return _envoyer(_recipients(), sujet, corps,
                    construire_creation_selection_html(comp, resume))


def notifier_rappel_club(club_email, club_nom, competition_nom,
                         date_limite, jours_restants, lien, rappel=None, autres=None,
                         manquants=None):
    sujet, corps = construire_rappel(club_nom, competition_nom,
                                     date_limite, jours_restants, lien, rappel=rappel,
                                     autres=autres, manquants=manquants)
    html = construire_rappel_html(club_nom, competition_nom, date_limite, jours_restants, lien,
                                  rappel=rappel, autres=autres, manquants=manquants)
    adresses = _adresses(club_email)
    if not adresses:
        return {"sent": False, "dry_run": False, "recipients": [],
                "subject": sujet, "error": ADRESSE_MANQUANTE}
    return _envoyer(adresses, sujet, corps, html)


def notifier_invitation_club(club_email, club_nom, competition_nom, date_limite, lien,
                             rappel=None, autres=None):
    """Envoie au club (mail principal + secondaire) son lien de confirmation."""
    adresses = _adresses(club_email)
    if not adresses:
        return {"sent": False, "dry_run": False, "recipients": [],
                "subject": None, "error": "Aucune adresse pour ce club"}
    sujet, corps = construire_invitation(club_nom, competition_nom, date_limite, lien,
                                         rappel=rappel, autres=autres)
    html = construire_invitation_html(club_nom, competition_nom, date_limite, lien,
                                      rappel=rappel, autres=autres)
    return _envoyer(adresses, sujet, corps, html)
