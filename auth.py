import hmac
import os

from flask import Response, request

TOKEN_HEADER = "X-Secret-Token"
PUBLIC_PATHS = {"/health"}


def get_api_token():
    return os.environ.get("SMARTHOME_TOKEN", "")


def register_token_auth(app, token=None):
    """Require the shared secret header on every endpoint except PUBLIC_PATHS.

    If no token is configured, every protected request is refused (fail closed).
    """
    expected = get_api_token() if token is None else token

    @app.before_request
    def _require_token():
        if request.path in PUBLIC_PATHS:
            return None
        if not expected:
            print("SMARTHOME_TOKEN is not configured; refusing request")
            return Response("API token is not configured", status=503,
                            mimetype="text/plain; charset=utf-8")
        supplied = request.headers.get(TOKEN_HEADER, "")
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            return Response("Unauthorized", status=401,
                            mimetype="text/plain; charset=utf-8")
        return None
