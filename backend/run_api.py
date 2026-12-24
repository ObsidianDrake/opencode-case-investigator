import argparse
import http.client
import json
import logging
import os

from urllib.parse import urlsplit

from waitress import create_server

from app import create_app
from investigator.service_logs import configure_logging
from investigator.settings import load_settings


def register_route(api, prefix, host, port):
    endpoint = urlsplit(api["url"])
    if (endpoint.scheme not in ("http", "https") or not endpoint.hostname
            or endpoint.username is not None or endpoint.query or endpoint.fragment):
        raise ValueError("Invalid server.traefik-api.url")
    if host in ("", "*", "0.0.0.0", "::"):
        raise ValueError("Set server.bind_host to an address reachable from Traefik")
    if ":" in host:
        host = "[" + host + "]"
    target = "http://%s:%s" % (host, port)
    body = {"pathPrefix": prefix, "stripPrefix": False, "upstreams": [target], "probePath": prefix + "/"}
    client = http.client.HTTPSConnection if endpoint.scheme == "https" else http.client.HTTPConnection
    connection = client(endpoint.hostname, endpoint.port, timeout=30)
    try:
        connection.request("PUT", endpoint.path.rstrip("/") + "/v1/routes/case-investigator",
                           body=json.dumps(body), headers={"Authorization": "Bearer " + api["token"],
                                                          "Content-Type": "application/json"})
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            raise ValueError("Traefik-API route registration returned HTTP %s" % response.status)
    finally:
        connection.close()
    logging.info("Registered Traefik route %s to %s", prefix, target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", help="Path to config.yml (default: current directory)")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        settings = load_settings(args.config)
        if not settings.get("CASE_STATE"):
            raise ValueError("Missing configuration: server.state_dir")
        configure_logging(settings)
        logging.info("Initializing database and application")
        app = create_app(settings)
    except (ValueError, OSError) as error:
        parser.exit(2, "Configuration error: %s\n" % error)
    host = settings.get("BIND_HOST", "127.0.0.1")
    prefix = settings.get("CASE_PREFIX", "/case-investigator")
    port = settings["PORT"]
    try:
        server = create_server(app, host=host, port=port, threads=12, max_request_body_size=6*1024*1024)
    except OSError as error:
        parser.exit(2, "Cannot listen on %s:%s: %s\n" % (host, port, error))
    try:
        api = settings.get("ROUTE_API")
        if isinstance(api, dict):
            register_route(api, prefix, host, port)
        server.print_listen("Serving on http://{}:{}")
        app.extensions["model_probes"].start(app)
        server.run()
    except (ValueError, OSError, http.client.HTTPException) as error:
        parser.exit(2, "Startup error: %s\n" % error)
    finally:
        app.extensions["model_probes"].stop()
        server.close()
