"""Les copies de la base et des réglages de prod ne doivent jamais partir sur GitHub (dépôt public)."""
import os
import shutil
import subprocess

import pytest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ignore(nom):
    return subprocess.run(["git", "check-ignore", "-q", "--no-index", nom], cwd=RACINE).returncode == 0


@pytest.mark.skipif(not shutil.which("git") or not os.path.exists(os.path.join(RACINE, ".git")),
                    reason="hors dépôt git")
def test_copies_sensibles_ignorees():
    for nom in ("plateforme.db", "plateforme.db.bak-20261222-equipes", "plateforme.db.bak.20260701_0815",
                "plateforme.db-journal", "prod_settings.py", "prod_settings.py.bak-test-20261218"):
        assert _ignore(nom), nom
    assert not _ignore("prod_settings_example.py")
