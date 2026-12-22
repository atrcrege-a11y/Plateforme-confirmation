"""Les données de démonstration ont des dates limites passées : la page club est
testée comme si l'on était avant. Les tests de clôture donnent leur propre date."""
import datetime

import pytest

import saisie


@pytest.fixture(autouse=True)
def avant_les_dates_limites(monkeypatch):
    monkeypatch.setattr(saisie, "aujourdhui", lambda: datetime.date(2026, 1, 15))
