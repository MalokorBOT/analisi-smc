from .csv_dukascopy import DukascopyCSV
from .csv_mt5_export import MT5ExportCSV

CONNECTORS = {"csv_dukascopy": DukascopyCSV, "csv_mt5_export": MT5ExportCSV}


def make_connector(name: str, path: str, feed_cfg: dict, instrument: dict):
    return CONNECTORS[name](path=path, feed_cfg=feed_cfg, instrument=instrument)
