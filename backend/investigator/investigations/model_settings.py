from ..database import db
from ..runtime import runtime


def current_model():
    row = db().execute("SELECT value FROM service_settings WHERE name='investigation_model'").fetchone()
    return row["value"] if row else runtime().default_model
