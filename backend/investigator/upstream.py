import json
import logging
import socket
import time
from http import HTTPStatus
from http.client import HTTPException as HTTPProtocolError
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from flask import abort
from werkzeug.exceptions import ServiceUnavailable

logger = logging.getLogger(__name__)


def remote(operation, url, data=None, headers=None, form=False, timeout=150, auth_error=None, method=None):
    started = time.monotonic()
    body = None
    headers = dict(headers or {})
    if data is not None:
        body = urlencode(data).encode() if form else json.dumps(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=timeout) as response:
            return json.load(response)
    except (ValueError, URLError, OSError, HTTPProtocolError) as exc:
        target = urlsplit(url)
        if isinstance(exc, HTTPError):
            try:
                reason = "HTTP %s %s" % (exc.code, HTTPStatus(exc.code).phrase)
            except ValueError:
                reason = "HTTP %s" % exc.code
            if method == "DELETE" and exc.code == 404:
                # Only a structured OpenCode not-found response confirms absence.
                try:
                    error = json.load(exc)
                except (ValueError, OSError, HTTPProtocolError):
                    error = None
                if isinstance(error, dict) and error.get("name") == "NotFoundError":
                    exc.close()
                    return True
            exc.close()
        elif isinstance(exc, ValueError):
            reason = "invalid JSON or response encoding"
        else:
            cause = exc.reason if isinstance(exc, URLError) else exc
            reason = type(cause).__name__
            if isinstance(cause, (socket.timeout, TimeoutError)):
                reason = "timeout (limit=%ss)" % timeout
            elif isinstance(cause, OSError) and cause.errno is not None:
                reason += " errno=%s %s" % (cause.errno, cause.strerror)
        logger.error("%s failed host=%s reason=%s elapsed=%.3fs", operation,
                     target.netloc.rsplit("@", 1)[-1], reason,
                     time.monotonic() - started)
        if auth_error and isinstance(exc, HTTPError) and exc.code in (401, 403):
            abort(502, auth_error)
        failure = ServiceUnavailable("上游服務無法回應，請稍後重試。")
        failure.log_reason = reason
        raise failure from None
