from flask import Flask

from auth import TOKEN_HEADER, register_token_auth


def make_client(token):
    app = Flask(__name__)
    app.testing = True
    register_token_auth(app, token=token)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/aircon/on")
    def aircon_on():
        return "on"

    return app.test_client()


def test_health_is_public():
    assert make_client("secret").get("/health").status_code == 200


def test_missing_token_is_rejected():
    assert make_client("secret").post("/aircon/on").status_code == 401


def test_wrong_token_is_rejected():
    client = make_client("secret")
    response = client.post("/aircon/on", headers={TOKEN_HEADER: "wrong"})
    assert response.status_code == 401


def test_correct_token_is_accepted():
    client = make_client("secret")
    response = client.post("/aircon/on", headers={TOKEN_HEADER: "secret"})
    assert response.status_code == 200


def test_unconfigured_token_fails_closed():
    client = make_client("")
    assert client.post("/aircon/on", headers={TOKEN_HEADER: ""}).status_code == 503
    assert client.get("/health").status_code == 200
