-- ════════════════════════════════════════════════════════════════
-- Plateforme Confirmation LREGE — schéma SQLite (v1)
-- Auth : lien magique par (club, compétition) via confirmation.token
-- ════════════════════════════════════════════════════════════════
PRAGMA foreign_keys = ON;

-- Référentiel ------------------------------------------------------
CREATE TABLE IF NOT EXISTS club (
    id        INTEGER PRIMARY KEY,
    nom       TEXT NOT NULL,
    code_ffe  TEXT UNIQUE,
    email     TEXT NOT NULL,
    correspondant TEXT,
    email2    TEXT
);

CREATE TABLE IF NOT EXISTS competition (
    id              INTEGER PRIMARY KEY,
    nom             TEXT NOT NULL,
    categorie       TEXT NOT NULL,                 -- M15, M17, M20, Senior, V1..V4
    format          TEXT NOT NULL CHECK(format IN ('individuel','equipe')),
    arme            TEXT,
    genre           TEXT,
    date            TEXT,
    lieu            TEXT,
    date_limite     TEXT,
    -- bloc arbitrage (contrat export 1.4 / REGLES.md §5)
    arbitres_requis INTEGER NOT NULL DEFAULT 0,    -- bool 0/1
    type_arbitrage  TEXT NOT NULL DEFAULT 'none'
                    CHECK(type_arbitrage IN ('none','standard','master')),
    seuil1          INTEGER NOT NULL DEFAULT 4,
    seuil2          INTEGER NOT NULL DEFAULT 9,
    source_arbitres TEXT NOT NULL DEFAULT 'aucun',
    -- archivage (v6) : masquée du dashboard, lien club en lecture seule
    archivee        INTEGER NOT NULL DEFAULT 0,    -- bool 0/1
    date_archivage  TEXT,
    rappel          TEXT,                          -- v8 : rappel quotas et critères (texte libre)
    distincte       INTEGER NOT NULL DEFAULT 0     -- v12 : 1 = « compétition différente » (pas un changement de date)
);

-- Armes pratiquées par club (v9) : remplies à chaque import de sélection
CREATE TABLE IF NOT EXISTS club_arme (
    club_id INTEGER NOT NULL REFERENCES club(id) ON DELETE CASCADE,
    arme    TEXT NOT NULL,                         -- epee | fleuret | sabre | sabre_laser
    PRIMARY KEY (club_id, arme)
);

-- Anciens noms des clubs renommés (v12) : SelecGE peut encore les envoyer
CREATE TABLE IF NOT EXISTS club_alias (
    cle     TEXT PRIMARY KEY,                      -- nom normalisé (clubs.cle)
    club_id INTEGER NOT NULL REFERENCES club(id) ON DELETE CASCADE
);

-- Suivi export / purge par saison (v6) -------------------------------
CREATE TABLE IF NOT EXISTS archive_saison (
    saison      TEXT PRIMARY KEY,                  -- '2025-2026'
    date_export TEXT,
    exporte_par TEXT,
    date_purge  TEXT,
    purge_par   TEXT,
    nb_purgees  INTEGER
);

-- Qualifiés (importés de l'export SelecGE) -------------------------
CREATE TABLE IF NOT EXISTS qualifie (
    id              INTEGER PRIMARY KEY,
    competition_id  INTEGER NOT NULL REFERENCES competition(id) ON DELETE CASCADE,
    club_id         INTEGER NOT NULL REFERENCES club(id)        ON DELETE CASCADE,
    nom             TEXT NOT NULL,
    prenom          TEXT NOT NULL,
    section         TEXT,                          -- 'qualifie' | 'remplacant' | 'N1'..'N3'
    equipe          TEXT,                          -- nom d'équipe si format=equipe, sinon NULL
    rang            INTEGER,
    rang_label      TEXT,                          -- 'CL NAT 24' / 'CL GE 3' : rang affiché tel quel (préfixe conservé)
    genre           TEXT,                          -- 'H' | 'D' (onglets H/D page confirmation) ; NULL si non fourni
    absent_import   TEXT,                          -- v12 : date de l'envoi SelecGE où le tireur ne figurait plus
    ajoute_par      TEXT,                          -- v13 : ajouté à la main par le secrétariat (ajouts.py)
    ajoute_le       TEXT
);

-- Acte de confirmation du club (1 par club × compétition) ----------
CREATE TABLE IF NOT EXISTS confirmation (
    id                  INTEGER PRIMARY KEY,
    competition_id      INTEGER NOT NULL REFERENCES competition(id) ON DELETE CASCADE,
    club_id             INTEGER NOT NULL REFERENCES club(id)        ON DELETE CASCADE,
    token               TEXT NOT NULL UNIQUE,                       -- lien magique
    statut              TEXT NOT NULL DEFAULT 'en_attente'
                        CHECK(statut IN ('en_attente','confirmee')),
    date_confirmation   TEXT,
    confirme_par_email  TEXT,
    corrige_par         TEXT,                       -- email admin/secrétariat si correction manuelle
    date_correction     TEXT,
    lien_envoye_le      TEXT,                       -- dernier envoi du lien depuis le tableau de bord
    lien_envoye_par     TEXT,
    cree_le             TEXT,                       -- v12 : import qui a créé la ligne
    mail_objet          TEXT,                       -- v12 : dernier mail tenté pour ce club
    mail_le             TEXT,
    mail_erreur         TEXT,                       -- NULL = parti
    UNIQUE(competition_id, club_id)
);

-- Ce que le club confirme réellement -------------------------------
CREATE TABLE IF NOT EXISTS participation_tireur (
    id              INTEGER PRIMARY KEY,
    confirmation_id INTEGER NOT NULL REFERENCES confirmation(id) ON DELETE CASCADE,
    qualifie_id     INTEGER          REFERENCES qualifie(id)     ON DELETE SET NULL,
    present         INTEGER NOT NULL DEFAULT 1,                   -- bool 0/1
    taille_veste    TEXT,                                         -- M15
    categorie_age   TEXT                                          -- Vétérans : 'V1-V2' | 'V3-V4'
);

-- Arbitres saisis par le club --------------------------------------
CREATE TABLE IF NOT EXISTS arbitre (
    id              INTEGER PRIMARY KEY,
    confirmation_id INTEGER NOT NULL REFERENCES confirmation(id) ON DELETE CASCADE,
    nom             TEXT NOT NULL,
    prenom          TEXT NOT NULL,
    club            TEXT NOT NULL,
    -- niveaux officiels LREGE (cf. SelecGE feuille.py / dropdown Excel)
    niveau          TEXT NOT NULL CHECK(niveau IN
                    ('regional_formation','regional',
                     'national_formation','national','international'))
);

-- Relances envoyées (v12) : une seule par palier et par date limite
CREATE TABLE IF NOT EXISTS relance (
    confirmation_id INTEGER NOT NULL REFERENCES confirmation(id) ON DELETE CASCADE,
    palier          INTEGER NOT NULL,              -- 10, 7 ou 3 jours avant la date limite
    date_limite     TEXT NOT NULL,                 -- ISO : une date reportée relance à nouveau
    envoyee_le      TEXT NOT NULL,
    PRIMARY KEY (confirmation_id, palier, date_limite)
);

-- Échecs de connexion récents (v12) : blocage temporaire
CREATE TABLE IF NOT EXISTS echec_connexion (
    email TEXT NOT NULL,
    ip    TEXT NOT NULL,
    quand REAL NOT NULL
);

-- Index ------------------------------------------------------------
CREATE INDEX IF NOT EXISTS ix_qualifie_comp     ON qualifie(competition_id);
CREATE INDEX IF NOT EXISTS ix_qualifie_club     ON qualifie(club_id);
CREATE INDEX IF NOT EXISTS ix_confirmation_comp ON confirmation(competition_id);
CREATE INDEX IF NOT EXISTS ix_confirmation_tok  ON confirmation(token);
CREATE INDEX IF NOT EXISTS ix_partic_conf       ON participation_tireur(confirmation_id);
CREATE INDEX IF NOT EXISTS ix_arbitre_conf      ON arbitre(confirmation_id);

-- Comptes d'accès au dashboard (admin / secrétariat) ---------------
CREATE TABLE IF NOT EXISTS utilisateur (
    id        INTEGER PRIMARY KEY,
    email     TEXT NOT NULL UNIQUE,
    nom       TEXT NOT NULL,
    mdp_hash  TEXT NOT NULL,
    role      TEXT NOT NULL CHECK(role IN ('admin','secretariat'))
);
