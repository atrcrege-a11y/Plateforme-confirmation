"""migrate.py — Création / migration de la base SQLite."""
import os
import re
from db import get_connection, DB_PATH, BASE_DIR

SCHEMA_VERSION = 13  # incrémenter à chaque nouvelle migration

MIGRATIONS = {
    2: [
        "CREATE TABLE IF NOT EXISTS utilisateur ("
        " id INTEGER PRIMARY KEY,"
        " email TEXT NOT NULL UNIQUE,"
        " nom TEXT NOT NULL,"
        " mdp_hash TEXT NOT NULL,"
        " role TEXT NOT NULL CHECK(role IN ('admin','secretariat')))",
    ],
    3: [
        "ALTER TABLE confirmation ADD COLUMN corrige_par TEXT",
        "ALTER TABLE confirmation ADD COLUMN date_correction TEXT",
    ],
    4: [
        "ALTER TABLE qualifie ADD COLUMN genre TEXT",
    ],
    5: [
        "ALTER TABLE qualifie ADD COLUMN rang_label TEXT",
    ],
    6: [
        "ALTER TABLE competition ADD COLUMN archivee INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE competition ADD COLUMN date_archivage TEXT",
        "CREATE TABLE IF NOT EXISTS archive_saison ("
        " saison TEXT PRIMARY KEY,"
        " date_export TEXT, exporte_par TEXT,"
        " date_purge TEXT, purge_par TEXT, nb_purgees INTEGER)",
    ],
    7: [  # annuaire des clubs (page /clubs, import/export Excel)
        "ALTER TABLE club ADD COLUMN correspondant TEXT",
        "ALTER TABLE club ADD COLUMN email2 TEXT",
    ],
    8: [  # rappel quotas et critères, saisi par compétition (Clément, 2026-12-18)
        "ALTER TABLE competition ADD COLUMN rappel TEXT",
    ],
    9: [  # armes des clubs (page Clubs), remplies à l'import ; reprise de l'existant
        "CREATE TABLE IF NOT EXISTS club_arme ("
        " club_id INTEGER NOT NULL REFERENCES club(id) ON DELETE CASCADE,"
        " arme TEXT NOT NULL, PRIMARY KEY (club_id, arme))",
        "INSERT OR IGNORE INTO club_arme(club_id, arme) "
        " SELECT DISTINCT q.club_id, co.arme FROM qualifie q "
        " JOIN competition co ON co.id = q.competition_id "
        " WHERE co.arme IS NOT NULL AND co.arme <> ''",
    ],
    10: [  # envoi du lien au club depuis le tableau de bord (Clément, 2026-12-19)
        "ALTER TABLE confirmation ADD COLUMN lien_envoye_le TEXT",
        "ALTER TABLE confirmation ADD COLUMN lien_envoye_par TEXT",
    ],
    # 11 : la v10 avait été publiée sans sa migration (bases marquées 10 sans les
    # colonnes) : on rejoue les mêmes ajouts, ignorés si la colonne existe déjà.
    11: [
        "ALTER TABLE confirmation ADD COLUMN lien_envoye_le TEXT",
        "ALTER TABLE confirmation ADD COLUMN lien_envoye_par TEXT",
    ],
    12: [  # points 6 et 8 à 13 de l'audit du 22/12/2026
        "ALTER TABLE competition ADD COLUMN distincte INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE qualifie ADD COLUMN absent_import TEXT",
        "ALTER TABLE confirmation ADD COLUMN cree_le TEXT",
        "ALTER TABLE confirmation ADD COLUMN mail_objet TEXT",
        "ALTER TABLE confirmation ADD COLUMN mail_le TEXT",
        "ALTER TABLE confirmation ADD COLUMN mail_erreur TEXT",
        "CREATE TABLE IF NOT EXISTS club_alias ("
        " cle TEXT PRIMARY KEY,"
        " club_id INTEGER NOT NULL REFERENCES club(id) ON DELETE CASCADE)",
        "CREATE TABLE IF NOT EXISTS relance ("
        " confirmation_id INTEGER NOT NULL REFERENCES confirmation(id) ON DELETE CASCADE,"
        " palier INTEGER NOT NULL, date_limite TEXT NOT NULL, envoyee_le TEXT NOT NULL,"
        " PRIMARY KEY (confirmation_id, palier, date_limite))",
        "CREATE TABLE IF NOT EXISTS echec_connexion ("
        " email TEXT NOT NULL, ip TEXT NOT NULL, quand REAL NOT NULL)",
    ],
    13: [  # tireurs ajoutés par le secrétariat (Clément, 2026-12-22)
        "ALTER TABLE qualifie ADD COLUMN ajoute_par TEXT",
        "ALTER TABLE qualifie ADD COLUMN ajoute_le TEXT",
    ],
}

_ADD_COL = re.compile(r"^\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)", re.IGNORECASE)


def _executer(conn, stmt):
    """Exécute une instruction de migration ; un ajout de colonne déjà présente est ignoré."""
    m = _ADD_COL.match(stmt)
    if m:
        table, col = m.groups()
        if col in [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]:
            return
    conn.execute(stmt)


def _apply_base_schema(conn):
    with open(os.path.join(BASE_DIR, "schema.sql"), encoding="utf-8") as f:
        conn.executescript(f.read())


def migrate(db_path=None):
    """Crée/migre la base et retourne la version finale."""
    conn = get_connection(db_path)
    try:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        if current == 0:
            _apply_base_schema(conn)
            current = SCHEMA_VERSION  # base neuve = schema.sql complet, pas de migration à rejouer
        for version in sorted(MIGRATIONS):
            if version > current:
                for stmt in MIGRATIONS[version]:
                    _executer(conn, stmt)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


if __name__ == "__main__":
    v = migrate()
    print(f"Base migrée : {DB_PATH} (schema_version={v})")
