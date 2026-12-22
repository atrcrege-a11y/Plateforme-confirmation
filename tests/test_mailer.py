"""Tests notifications — dry-run, destinataires, contenu nominatif. Aucun envoi réel."""
import os
import mailer


def _clean_env():
    for k in ("SMTP_HOST", "NOTIF_RECIPIENTS"):
        os.environ.pop(k, None)


TIREURS = [
    {"nom": "Durand", "prenom": "Léa", "present": True, "taille_veste": "M",
     "categorie_age": None},
    {"nom": "Petit", "prenom": "Tom", "present": True, "taille_veste": None,
     "categorie_age": "V1-V2"},
    {"nom": "Absent", "prenom": "Paul", "present": False, "taille_veste": None,
     "categorie_age": None},
]
ARBITRES = [{"nom": "Roy", "prenom": "Max", "club": "Nancy", "niveau": "national"}]


def test_date_fr_format():
    # ISO -> français ; déjà français ou vide inchangés
    assert mailer._date_fr("2026-06-05") == "05/06/2026"
    assert mailer._date_fr("2026-06-05T14:30") == "05/06/2026"
    assert mailer._date_fr("13/06/2026") == "13/06/2026"
    assert mailer._date_fr(None) == ""


def test_date_limite_fr_dans_mails():
    _, corps = mailer.construire_rappel("CE X", "Compét Y", "2026-06-05", 3, "http://l")
    assert "05/06/2026" in corps and "2026-06-05" not in corps
    _, corps2 = mailer.construire_creation_selection(
        {"nom": "X", "date_limite": "2026-06-05"}, {"clubs": 2, "qualifies_recus": 5})
    assert "05/06/2026" in corps2 and "2026-06-05" not in corps2


def test_message_detail_nominatif():
    sujet, corps = mailer.construire_message("CDF M15", "Escrime Nancy", TIREURS, ARBITRES)
    assert "Escrime Nancy" in sujet and "CDF M15" in sujet
    assert "Tireurs confirmés (2)" in corps and "Tireurs désistés (1)" in corps
    assert "Léa Durand — veste M" in corps
    assert "Tom Petit — V1-V2" in corps
    assert "Paul Absent" in corps
    assert "Max Roy (Nancy, national)" in corps


def test_dry_run_sans_smtp():
    _clean_env()
    r = mailer.notifier_confirmation("CDF M15", "Nancy", TIREURS, ARBITRES)
    assert r["dry_run"] is True and r["sent"] is False and r["error"] is None
    assert "atrcrege@gmail.com" in r["recipients"]
    assert "thomas.ducourant@gmail.com" in r["recipients"]


def test_destinataires_surchargeables():
    _clean_env()
    os.environ["NOTIF_RECIPIENTS"] = "administration@crege.fr"
    try:
        r = mailer.notifier_confirmation("X", "Y", TIREURS, [])
        assert r["recipients"] == ["administration@crege.fr"]
    finally:
        os.environ.pop("NOTIF_RECIPIENTS", None)


def test_message_html_visuel():
    # Reproduit le détail club du dashboard : table tireurs + badges.
    tireurs = [
        {"nom": "Durand", "prenom": "Léa", "present": True, "taille_veste": "M",
         "categorie_age": None, "equipe": None, "section": "Hommes — Qualifiés"},
        {"nom": "Absent", "prenom": "Paul", "present": False, "taille_veste": None,
         "categorie_age": None, "equipe": None, "section": "Dames — Remplaçants"},
    ]
    html = mailer.construire_message_html("CDF M15", "Escrime Nancy", tireurs, ARBITRES)
    # En-tête
    assert "Escrime Nancy" in html and "CDF M15" in html
    assert "Confirmé" in html
    assert "1/2" in html  # 1 présent / 2 tireurs
    # Colonnes du tableau (mêmes intitulés que le dashboard)
    for col in ("Tireur", "Équipe / section", "Participation", "Veste"):
        assert col in html
    # Lignes tireurs : nom, section, présence, veste
    assert "Durand Léa" in html and "Hommes — Qualifiés" in html
    assert "Absent Paul" in html and "Dames — Remplaçants" in html
    assert "Confirmé" in html and "Désisté" in html
    # Badges colorés (vert présent / rouge absent), comme le dashboard
    assert "#2f7d4f" in html and "#b3261e" in html
    # Arbitre nominatif
    assert "Max Roy" in html


def test_notif_confirmation_envoie_html(monkeypatch):
    # notifier_confirmation doit passer une version HTML à _envoyer.
    captures = {}

    def fake_envoyer(recipients, sujet, corps, html=None):
        captures["html"] = html
        captures["corps"] = corps
        return {"sent": True, "dry_run": False, "recipients": recipients,
                "subject": sujet, "error": None}

    monkeypatch.setattr(mailer, "_envoyer", fake_envoyer)
    mailer.notifier_confirmation("CDF M15", "Escrime Nancy", TIREURS, ARBITRES)
    assert captures["html"] and "<table" in captures["html"]
    assert "Escrime Nancy" in captures["html"]
    assert captures["corps"]  # version texte conservée


# -- Accusé de réception AU CLUB (avec détail) -------------------------

def test_accuse_club_detail():
    sujet, corps = mailer.construire_accuse_club(
        "CDF Équipes Sabre", "CE Strasbourg", TIREURS, ARBITRES)
    assert "enregistrée" in sujet and "CDF Équipes Sabre" in sujet
    assert "bien été enregistrée" in corps
    assert "Confirmés (2)" in corps
    assert "Léa Durand — veste M" in corps          # détail présent
    assert "Max Roy (Nancy, national)" in corps      # arbitre


def test_message_html_intro_optionnel():
    sans = mailer.construire_message_html("X", "Club Y", TIREURS, [])
    avec = mailer.construire_message_html("X", "Club Y", TIREURS, [], intro="Merci !")
    assert "Merci !" not in sans          # rétro-compatible (secrétariat inchangé)
    assert "Merci !" in avec


def test_accuse_html_montre_la_division():
    eq = [{"nom": "GE Sabre 1", "prenom": "", "present": 1,
           "equipe": "N1 — Hommes", "section": "N1", "taille_veste": None}]
    html = mailer.construire_message_html("CDF", "CE Strasbourg", eq, [],
                                          intro="Votre confirmation a bien été enregistrée. Merci !")
    assert "N1 — Hommes" in html and "bien été enregistrée" in html


def test_notifier_accuse_club_vers_le_club():
    _clean_env()
    r = mailer.notifier_accuse_club("CDF", "CE X", "club@example.fr", TIREURS, ARBITRES)
    assert r["recipients"] == ["club@example.fr"]
    assert r["dry_run"] is True and r["sent"] is False


def test_notifier_accuse_club_sans_email_ne_part_pas():
    r = mailer.notifier_accuse_club("CDF", "CE X", "", TIREURS, [])
    assert r["sent"] is False and r["recipients"] == []
    assert r["error"] == mailer.ADRESSE_MANQUANTE


# -- Modification par le club + notification de création ----------------

def test_message_modification_label():
    sujet, corps = mailer.construire_message("CDF", "CE X", TIREURS, ARBITRES, modification=True)
    assert sujet.startswith("[Modification LREGE]")
    assert "a MODIFIÉ" in corps


def test_accuse_modification_label():
    sujet, corps = mailer.construire_accuse_club("CDF", "CE X", TIREURS, [], modification=True)
    assert "mise à jour" in sujet.lower()
    assert "mise à jour" in corps.lower()


def test_notifier_confirmation_modification_html(monkeypatch):
    cap = {}

    def fake(recipients, sujet, corps, html=None):
        cap.update(sujet=sujet, html=html)
        return {"sent": True, "dry_run": False, "recipients": recipients,
                "subject": sujet, "error": None}

    monkeypatch.setattr(mailer, "_envoyer", fake)
    mailer.notifier_confirmation("CDF", "CE X", TIREURS, ARBITRES, modification=True)
    assert cap["sujet"].startswith("[Modification LREGE]")
    assert "Modifié" in cap["html"] and "MODIFIÉE" in cap["html"]


def test_creation_selection_contenu():
    comp = {"nom": "CDF Sabre Seniors", "categorie": "Seniors", "format": "equipe",
            "arme": "sabre", "genre": "HD", "date_limite": "10/03/2026"}
    sujet, corps = mailer.construire_creation_selection(comp, {"clubs": 5, "qualifies_recus": 12})
    assert "Nouvelle sélection" in sujet and "CDF Sabre Seniors" in sujet
    assert "Clubs concernés : 5" in corps and "12" in corps


def test_notifier_creation_vers_secretariat():
    _clean_env()
    r = mailer.notifier_creation_selection({"nom": "X"}, {"clubs": 1, "qualifies_recus": 1})
    assert "atrcrege@gmail.com" in r["recipients"]
    assert "thomas.ducourant@gmail.com" in r["recipients"]
    assert r["dry_run"] is True


# -- Liens cliquables (retours Thomas, 2026-12-18) -----------------------

def test_accuse_club_contient_lien_modification():
    lien = "https://exemple.test/c/tok-abc"
    _, corps = mailer.construire_accuse_club("CDF", "CE X", TIREURS, ARBITRES, lien=lien)
    assert lien in corps
    html = mailer.construire_message_html("CDF", "CE X", TIREURS, ARBITRES, lien=lien)
    assert f'href="{lien}"' in html and "Modifier mes tireurs ici" in html
    # sans lien (mail secrétariat) : pas de bouton
    assert "Modifier mes tireurs ici" not in mailer.construire_message_html("CDF", "CE X", TIREURS, [])


def test_rappel_html_lien_cliquable():
    lien = "https://exemple.test/c/tok-abc"
    html = mailer.construire_rappel_html("CE X", "CDF", "2027-01-15", 3, lien)
    assert f'href="{lien}"' in html and "Je valide mes tireurs ici" in html


def test_recap_club_montre_les_sans_reponse():
    tireurs = [{"nom": "DURAND", "prenom": "Léa", "present": True, "taille_veste": "M"},
               {"nom": "ROY", "prenom": "Max", "present": False},
               {"nom": "PETIT", "prenom": "Zoé", "present": None}]
    _, corps = mailer.construire_accuse_club("CDF", "CE X", tireurs, [])
    assert "Sans réponse (1)" in corps and "- Zoé PETIT" in corps
    assert "Désistés (1)" in corps and "Zoé PETIT" not in corps.split("Désistés")[1].split("Sans réponse")[0]
    html = mailer.construire_message_html("CDF", "CE X", tireurs, [], lien="https://x.test/c/t")
    assert "1 tireur(s) sans réponse" in html and "Zoé PETIT" in html
    assert html.count(">Sans réponse<") == 1 and ">Désisté<" in html
    # aucun sans réponse : pas d'encadré
    assert "sans réponse</b>" not in mailer.construire_message_html("CDF", "CE X", tireurs[:2], [])


def test_recap_garcons_et_filles_en_deux_blocs():
    tireurs = [{"nom": "ANNE", "prenom": "Léa", "present": True, "genre": "D"},
               {"nom": "BRUNO", "prenom": "Max", "present": None, "genre": "H"},
               {"nom": "CLARA", "prenom": "Zoé", "present": False, "genre": "D"}]
    html = mailer.construire_message_html("CDF", "CE X", tireurs, [])
    g = html.index("Garçons")   # l'encadré « sans réponse » cite BRUNO plus haut
    assert g < html.index("BRUNO", g) < html.index("Filles") < html.index("ANNE", g)
    assert "(1/2 confirmés)" in html
    _, corps = mailer.construire_accuse_club("CDF", "CE X", tireurs, [])
    g, f = corps.index("GARÇONS"), corps.index("FILLES")
    assert g < corps.index("Max BRUNO") < f < corps.index("Léa ANNE")
    # sans genre : un seul bloc, pas de titre
    sans = [{k: v for k, v in t.items() if k != "genre"} for t in tireurs]
    assert "Garçons" not in mailer.construire_message_html("CDF", "CE X", sans, [])


def test_rappel_quotas_dans_les_mails():
    rap = "Quota LREGE : 2 places.\nOpen : à confirmer."
    html = mailer.construire_message_html("CDF", "CE X", TIREURS, [], rappel=rap)
    assert "Rappel quotas et critères" in html and "Quota LREGE : 2 places." in html
    _, corps = mailer.construire_accuse_club("CDF", "CE X", TIREURS, [], rappel=rap)
    assert "Rappel quotas et critères :" in corps and "Open : à confirmer." in corps
    assert "Quota LREGE" in mailer.construire_rappel_html("CE X", "CDF", "2027-01-15", 3, "https://x", rappel=rap)
    assert "Rappel quotas" not in mailer.construire_message_html("CDF", "CE X", TIREURS, [])


def test_mention_redirection_dans_les_mails_club():
    lien = "https://exemple.test/c/t"
    assert "Avertissement de redirection" in mailer.construire_message_html("C", "X", TIREURS, [], lien=lien)
    assert "Avertissement de redirection" in mailer.construire_accuse_club("C", "X", TIREURS, [], lien=lien)[1]
    assert "Avertissement de redirection" in mailer.construire_rappel("X", "C", "2027-01-15", 3, lien)[1]
    assert "Avertissement de redirection" in mailer.construire_rappel_html("X", "C", "2027-01-15", 3, lien)
    assert "Avertissement de redirection" not in mailer.construire_message_html("C", "X", TIREURS, [])


def test_mails_secretariat_contiennent_lien_plateforme(monkeypatch):
    monkeypatch.setenv("BASE_URL", "https://exemple.test/")
    lien = "https://exemple.test/dashboard"
    # confirmation / modification d'un club
    _, corps = mailer.construire_message("CDF", "CE X", TIREURS, ARBITRES)
    assert lien in corps
    envoyes = []
    monkeypatch.setattr(mailer, "_envoyer",
                        lambda r, s, c, h=None: envoyes.append((c, h)) or {"sent": True})
    mailer.notifier_confirmation("CDF", "CE X", TIREURS, ARBITRES)
    corps, html = envoyes[-1]
    assert lien in corps
    assert f'href="{lien}"' in html and "Voir sur la plateforme" in html
    assert "Modifier mes tireurs ici" not in html
    # nouvelle sélection importée
    mailer.notifier_creation_selection({"nom": "1/4 Finale"}, {"clubs": 2, "qualifies_recus": 5})
    corps, html = envoyes[-1]
    assert lien in corps
    assert f'href="{lien}"' in html and "1/4 Finale" in html
