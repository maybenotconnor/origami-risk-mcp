"""Sign-in over HTTP, with a stand-in OIDC provider on localhost."""

import base64
import hashlib
import json
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest
import uvicorn
from fastmcp.server.auth.providers.jwt import RSAKeyPair
from fastmcp.utilities.tests import asgi_server
from joserfc.jwk import RSAKey
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from origami_risk_mcp.server import create_auth, create_server

LIST_DOMAINS = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_domains", "arguments": {}}}
HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture(scope="module")
def provider():
    """An OIDC provider that signs in ada@example.com. Its access tokens are opaque."""
    keys = RSAKeyPair.generate()
    jwk = RSAKey.import_key(keys.public_key).as_dict() | {"kid": "k1", "alg": "RS256", "use": "sig"}
    server = uvicorn.Server(uvicorn.Config(Starlette(), port=0, log_level="error"))

    def discovery(_):
        return JSONResponse({
            "issuer": url, "authorization_endpoint": f"{url}/authorize", "token_endpoint": f"{url}/token",
            "jwks_uri": f"{url}/jwks", "response_types_supported": ["code"], "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
        })  # fmt: skip

    def token(_):
        claims = {"email": "ada@example.com"}
        id_token = keys.create_token(
            subject="ada", issuer=url, audience="client-id", additional_claims=claims, kid="k1"
        )
        return JSONResponse({"access_token": "opaque", "id_token": id_token, "token_type": "Bearer", "expires_in": 3600})

    server.config.app.routes.extend([
        Route("/.well-known/openid-configuration", discovery),
        Route("/token", token, methods=["POST"]),
        Route("/jwks", lambda _: JSONResponse({"keys": [jwk]})),
    ])  # fmt: skip
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    yield url
    server.should_exit = True
    thread.join()


@pytest.fixture
async def running(provider, origami, monkeypatch, tmp_path):
    settings = {
        "OIDC_CONFIG_URL": f"{provider}/.well-known/openid-configuration",
        "OIDC_CLIENT_ID": "client-id",
        "OIDC_CLIENT_SECRET": "client-secret",
        "PUBLIC_URL": "http://127.0.0.1",
        "JWT_SIGNING_KEY": "a-signing-key-for-tests-only",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("fastmcp.settings.home", tmp_path)
    async with asgi_server(create_server(origami, create_auth())) as server:
        yield server


@pytest.mark.parametrize("authorization", [None, "Bearer made-up"])
@pytest.mark.parametrize("method", ["initialize", "tools/list", "tools/call"])
async def test_nobody_gets_in_without_signing_in(running, fake, lines, method, authorization):
    headers = HEADERS | ({"Authorization": authorization} if authorization else {})
    async with running.http_client() as http:
        response = await http.post("/mcp", json=LIST_DOMAINS | {"method": method}, headers=headers)
    assert response.status_code == 401
    assert "resource_metadata" in response.headers["www-authenticate"]
    assert not fake.requests and not fake.sign_ins and not lines()


async def test_a_signed_in_person_can_call_tools_and_is_logged(running, provider, lines):
    callback = "http://localhost:5555/callback"
    verifier = "v" * 64
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    async with running.http_client(follow_redirects=False) as http:
        registered = await http.post("/register", json={
            "redirect_uris": [callback], "token_endpoint_auth_method": "none",
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        })  # fmt: skip
        client_id = registered.json()["client_id"]
        response = await http.get("/authorize", params={
            "response_type": "code", "client_id": client_id, "redirect_uri": callback, "state": "s",
            "code_challenge": challenge, "code_challenge_method": "S256", "resource": running.url,
        })  # fmt: skip
        consent = response.headers["location"]
        page = await http.get(consent)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text)[1]
        transaction = parse_qs(urlsplit(consent).query)["txn_id"][0]
        response = await http.post(
            "/consent", data={"txn_id": transaction, "csrf_token": csrf, "action": "approve"}
        )

        sent = urlsplit(response.headers["location"])
        assert response.headers["location"].startswith(f"{provider}/authorize")
        asked = parse_qs(sent.query)
        assert asked["scope"] == ["openid profile email"] and "resource" not in asked

        response = await http.get("/auth/callback", params={"code": "from-provider", "state": asked["state"][0]})
        code = parse_qs(urlsplit(response.headers["location"]).query)["code"][0]
        response = await http.post("/token", data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": callback,
            "client_id": client_id, "code_verifier": verifier, "resource": running.url,
        })  # fmt: skip
        token = response.json()["access_token"]

    async with running.client(auth=token) as client:
        await client.call_tool("list_domains")
    assert [json.loads(line) for line in lines()] == [
        {"person": "ada@example.com", "tool": "list_domains", "result": "ok", "returned": 4}
    ]


@pytest.mark.parametrize("missing", ["OIDC_CONFIG_URL", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "PUBLIC_URL", "JWT_SIGNING_KEY"])
async def test_http_does_not_start_without_every_sso_setting(running, monkeypatch, missing):
    monkeypatch.delenv(missing)
    with pytest.raises(SystemExit, match=missing):
        create_auth()
