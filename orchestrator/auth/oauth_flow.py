# ATLAS — OAuth Flow Scaffolding
# Phase: 0
# Role: Manages OAuth2 authorization code flow with automatic local HTTP server shutdown
# Depends on: orchestrator/auth/token_store.py, urllib, webbrowser

import json
import logging
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Dict, Any, Optional

from orchestrator.auth.token_store import save_token

logger = logging.getLogger(__name__)


def run_oauth_flow(service_config: Dict[str, Any]) -> Dict[str, Any]:
    """
    Executes OAuth flow:
    - Opens system browser to `auth_url`
    - Spins up temporary HTTP server on port defined in `redirect_uri`
    - Catches auth `code` query param and auto-shuts down server
    - Exchanges code for token dict at `token_url`
    - Calls `save_token(service_config["name"], token)`
    - Returns token dict
    """
    name = service_config["name"]
    auth_url = service_config["auth_url"]
    token_url = service_config["token_url"]
    client_id = service_config["client_id"]
    redirect_uri = service_config["redirect_uri"]
    scopes = service_config.get("scopes", [])

    parsed_redirect = urllib.parse.urlparse(redirect_uri)
    host = parsed_redirect.hostname or "localhost"
    port = parsed_redirect.port or 8080

    captured_code: Optional[str] = None
    server_error: Optional[str] = None

    class OAuthCallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            nonlocal captured_code, server_error
            query = urllib.parse.urlparse(self.path).query
            params = urllib.parse.parse_qs(query)
            
            if "code" in params:
                captured_code = params["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><h2>ATLAS Authorization Successful</h2><p>You can close this tab now.</p></body></html>")
            else:
                server_error = "Missing 'code' parameter in callback"
                self.send_response(400)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><h2>Authorization Failed</h2></body></html>")

        def log_message(self, format, *args):
            # Silence default HTTP server logging
            return

    server = HTTPServer((host, port), OAuthCallbackHandler)

    # Build auth URL with query parameters
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes)
    }
    if "accounts.google.com" in auth_url:
        params["access_type"] = "offline"
        params["prompt"] = "consent"
    full_auth_url = f"{auth_url}?{urllib.parse.urlencode(params)}"

    logger.info(f"Opening browser for OAuth flow [{name}]: {full_auth_url}")
    webbrowser.open(full_auth_url)

    # Handle single callback request then shut down immediately
    server.handle_request()
    server.server_close()

    if not captured_code:
        raise RuntimeError(f"OAuth flow failed for service '{name}': {server_error or 'No code received'}")

    # Exchange authorization code for token
    payload_dict = {
        "grant_type": "authorization_code",
        "code": captured_code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
    }
    if service_config.get("client_secret"):
        payload_dict["client_secret"] = service_config["client_secret"]
    token_payload = urllib.parse.urlencode(payload_dict).encode("utf-8")

    req = urllib.request.Request(token_url, data=token_payload, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")

    try:
        with urllib.request.urlopen(req) as resp:
            resp_body = resp.read().decode("utf-8")
            token_data = json.loads(resp_body)
    except Exception as e:
        logger.error(f"Token exchange failed for '{name}': {e}")
        raise

    save_token(name, token_data)
    return token_data
