"""migrate.py — Création / migration de la base SQLite."""
import os
from db import get_connection, DB_PATH, BASE_DIR

SCHEMA_VERSION = 10  # incrémenter à chaque nouvelle migration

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
}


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
                    conn.execute(stmt)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


if __name__ == "__main__":
    v = migrate()
    print(f"Base migrée : {DB_PATH} (schema_version={v})")
