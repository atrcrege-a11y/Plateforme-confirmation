"""horloge.py — Heure de Paris (le serveur PythonAnywhere est en UTC)."""
import datetime

try:
    from zoneinfo import ZoneInfo
    PARIS = ZoneInfo("Europe/Paris")
except Exception:  # Windows sans le paquet tzdata : heure du poste
    PARIS = None


def maintenant():
    return datetime.datetime.now(PARIS).replace(tzinfo=None)


def aujourdhui():
    return maintenant().date()


def horodatage():
    """« 2027-01-15T18:30:00 », format des dates enregistrées en base."""
    return maintenant().isoformat(timespec="seconds")
