from ..database import db
from ..runtime import runtime


def current_model(site):
    row = db().execute("SELECT model FROM site_models WHERE site=?", (site,)).fetchone()
    return row["model"] if row else runtime().default_model
