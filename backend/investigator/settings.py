"""Read deployment settings for the case investigator."""
import os
from pathlib import Path

import yaml


# Keep the legacy environment names at the boundary for existing deployments.
FIELDS = {
    "server": {"state_dir": "CASE_STATE", "public_origin": "PUBLIC_ORIGIN", "prefix": "CASE_PREFIX",
               "bind_host": "BIND_HOST", "port": "PORT", "session_secret": "SESSION_SECRET"},
    "gitea": {"url": "GITEA_BASE", "token": "GITEA_TOKEN", "client_id": "GITEA_CLIENT_ID", "client_secret": "GITEA_CLIENT_SECRET"},
    "opencode": {"local_site": "LOCAL_SITE", "workspace_root": "WORKSPACE_ROOT", "url": "OPENCODE_BASE", "model": "OPENCODE_MODEL", "username": "OPENCODE_SERVER_USERNAME",
                 "password": "OPENCODE_SERVER_PASSWORD"},
    "logging": {"directory": "LOG_DIR", "retention_days": "LOG_RETENTION_DAYS"},
}


def string_list(value, field, allow_empty=False):
    if (not isinstance(value, list) or (not value and not allow_empty)
            or any(not isinstance(item, str) or not item.strip() for item in value)):
        raise ValueError("%s requires a list of non-empty strings" % field)
    return [item.strip() for item in value]


def require_port(settings):
    if "PORT" not in settings:
        raise ValueError("Missing configuration: server.port")
    port = settings["PORT"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("server.port must be an integer between 1 and 65535")


def load_settings(path=None):
    filename = Path(path) if path is not None else Path("config.yml")
    try:
        with filename.open(encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except FileNotFoundError:
        if path is None and "CASE_STATE" in os.environ:
            settings = dict(os.environ)
            if "PORT" in settings:
                try:
                    settings["PORT"] = int(settings["PORT"])
                except ValueError:
                    raise ValueError("PORT must be an integer between 1 and 65535") from None
            require_port(settings)
            return settings
        raise ValueError("Configuration file not found: %s" % filename) from None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        location = " at line %d" % (mark.line + 1) if mark else ""
        raise ValueError("Invalid YAML in %s%s" % (filename, location)) from None
    if not isinstance(data, dict):
        raise ValueError("Configuration must be a YAML mapping")
    settings = {"CONFIG_DIR": str(filename.resolve().parent)}
    for section, fields in FIELDS.items():
        values = data.get(section, {})
        if not isinstance(values, dict):
            raise ValueError("%s requires a mapping" % section)
        for key, name in fields.items():
            if key in values:
                value = values[key]
                if key == "retention_days":
                    if type(value) is not int or value < 1:
                        raise ValueError("logging.retention_days must be a positive integer")
                elif key != "port" and not isinstance(value, str):
                    raise ValueError("%s.%s must be a string" % (section, key))
                settings[name] = value
    require_port(settings)
    api = data.get("server", {}).get("traefik-api", {})
    if not isinstance(api, dict) or type(api.get("enable", False)) is not bool:
        raise ValueError("server.traefik-api.enable must be a boolean")
    if api.get("enable"):
        for key in ("url", "token"):
            if not isinstance(api.get(key), str) or not api[key].strip():
                raise ValueError("Missing configuration: server.traefik-api.%s" % key)
        token = api["token"].strip()
        if not token.isascii() or not token.isprintable():
            raise ValueError("Invalid server.traefik-api.token")
        settings["ROUTE_API"] = {"url": api["url"].strip(), "token": token}
    settings["SSH_SITES"] = data.get("opencode", {}).get("ssh_sites", {})
    settings["MODEL_PROBES"] = data.get("opencode", {}).get("model_probes", {})
    policy = data.get("access_policy")
    if not isinstance(policy, dict):
        raise ValueError("access_policy requires a mapping")
    if set(policy) - {"account_email_domains", "excluded_account_prefixes"}:
        raise ValueError("Unknown access_policy field (expected account_email_domains or excluded_account_prefixes)")
    settings["INTERNAL_DOMAINS"] = string_list(policy.get("account_email_domains"),
                                              "access_policy.account_email_domains")
    settings["EXCLUDED_PREFIXES"] = string_list(policy.get("excluded_account_prefixes", []),
                                               "access_policy.excluded_account_prefixes", allow_empty=True)
    return settings


def internal_email(email, domains, prefixes):
    if not isinstance(email, str) or email.count("@") != 1:
        return False
    account, domain = (part.strip().lower() for part in email.split("@"))
    return bool(account and domain in domains and not account.startswith(prefixes))
