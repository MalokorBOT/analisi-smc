from pathlib import Path

from .csv_calendar import CalendarCSV
from .forexfactory import CalendarError, ForexFactorySource, load_archive

__all__ = ["CalendarCSV", "CalendarError", "ForexFactorySource", "load_archive", "load_calendar"]


def load_calendar(path: str):
    """Calendario storico per backtest e replay: una cartella = archivio Forex Factory, un file = CSV."""
    return load_archive(path) if Path(path).is_dir() else CalendarCSV(path).fetch()
