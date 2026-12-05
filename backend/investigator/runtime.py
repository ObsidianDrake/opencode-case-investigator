import base64
import re
from pathlib import Path

from flask import abort, current_app

from . import upstream
from .workspace.site_workspace import configured_sites

MODEL_PATTERN = re.compile(r"[^/\s\x00-\x1f\x7f]+(?:/[^/\s\x00-\x1f\x7f]+)+")


class Runtime:
    def __init__(self, env):
        self.env = env
        required = {"CASE_STATE": "server.state_dir", "PUBLIC_ORIGIN": "server.public_origin",
                    "GITEA_BASE": "gitea.url", "GITEA_CLIENT_ID": "gitea.client_id",
                    "GITEA_CLIENT_SECRET": "gitea.client_secret",
                    "INTERNAL_DOMAINS": "access_policy.account_email_domains", "OPENCODE_BASE": "opencode.url"}
        for name, field in required.items():
            if not env.get(name):
                raise ValueError("Missing configuration: " + field)
        default_model = env.get("OPENCODE_MODEL", "").strip()
        if default_model and not MODEL_PATTERN.fullmatch(default_model):
            raise ValueError("opencode.model must be providerID/modelID")

        def values(name, separator, default):
            raw = env.get(name, default)
            return raw.split(separator) if isinstance(raw, str) else raw

        self.domains = {item.strip().lower() for item in values("INTERNAL_DOMAINS", ",", []) if item.strip()}
        self.excluded = tuple(item.strip().lower() for item in values("EXCLUDED_PREFIXES", ",", "demo_") if item.strip())
        self.state = Path(env["CASE_STATE"]).resolve()
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        prefix = env.get("CASE_PREFIX", "/case-investigator")
        if not re.fullmatch(r"(/[a-zA-Z0-9_-]+)+", prefix):
            raise ValueError("Invalid CASE_PREFIX")
        self.base = env["GITEA_BASE"].rstrip("/")
        self.repository_token = env.get("GITEA_TOKEN", "").strip()
        self.public = env["PUBLIC_ORIGIN"].rstrip("/")
        self.callback = self.public + prefix + "/auth/callback"
        self.prefix = prefix
        self.default_model = default_model

    def configure_sites(self, local_key):
        self.local_key = local_key
        self.sites = configured_sites(self.env, local_key)
        self.site_keys = {config["name"]: key for key, config in self.sites.items()}

    def site_config(self, name):
        if name not in self.sites:
            abort(503, f"案件主機 {name} 未設定。")
        return self.sites[name]

    def opencode(self, operation, path, payload=None, timeout=150, method=None, site=None):
        config = self.site_config(self.local_key if site is None else site)
        headers = {}
        password = config.get("password", self.env.get("OPENCODE_SERVER_PASSWORD"))
        if password:
            username = config.get("username", self.env.get("OPENCODE_SERVER_USERNAME", "opencode"))
            auth = username + ":" + password
            headers["Authorization"] = "Basic " + base64.b64encode(auth.encode()).decode()
        return upstream.remote(operation, config["url"].rstrip("/") + path, payload, headers,
                               timeout=timeout, method=method)


def runtime() -> Runtime:
    return current_app.extensions["investigator"]
