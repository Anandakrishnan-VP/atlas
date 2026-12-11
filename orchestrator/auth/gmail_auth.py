# ATLAS — Gmail OAuth Engine
# Phase: 5
# Role: Configures Google OAuth2 credentials and integrates with Phase 0 token store & OAuth flow.
# Depends on: orchestrator/auth/token_store.py, orchestrator/auth/oauth_flow.py

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Optional

from orchestrator.auth.token_store import get_token, save_token, delete_token
from orchestrator.auth.oauth_flow import run_oauth_flow

logger = logging.getLogger(__name__)

GMAIL_SERVICE_NAME = "gmail"
GMAIL_CREDENTIALS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "gmail_credentials.json"

DEFAULT_GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events"
]


def _extract_google_creds(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Supports both flat ATLAS format and raw Google Cloud Console 'installed'/'web' JSON."""
    if "installed" in raw and isinstance(raw["installed"], dict):
        raw = raw["installed"]
    elif "web" in raw and isinstance(raw["web"], dict):
        raw = raw["web"]
    redirects = raw.get("redirect_uris")
    default_redirect = redirects[0] if isinstance(redirects, list) and redirects else "http://localhost:8080/oauth2callback"
    return {
        "client_id": raw.get("client_id"),
        "client_secret": raw.get("client_secret"),
        "redirect_uri": raw.get("redirect_uri", default_redirect),
    }


def save_gmail_client_credentials(client_id: str, client_secret: str, redirect_uri: str = "http://localhost:8080/oauth2callback") -> None:
    """Persists Google OAuth Desktop client credentials securely in OS keyring (and never into git-tracked files)."""
    save_token("gmail_oauth_client", {
        "client_id": client_id.strip(),
        "client_secret": client_secret.strip(),
        "redirect_uri": redirect_uri.strip() or "http://localhost:8080/oauth2callback",
    })


def load_gmail_credentials() -> Dict[str, Any]:
    """
    Loads Gmail client ID and secret from OS keyring, config/gmail_credentials.json,
    or environment variables.
    """
    client_id = os.environ.get("GMAIL_CLIENT_ID")
    client_secret = os.environ.get("GMAIL_CLIENT_SECRET")
    redirect_uri = os.environ.get("GMAIL_REDIRECT_URI", "http://localhost:8080/oauth2callback")

    keyring_client = get_token("gmail_oauth_client")
    if isinstance(keyring_client, dict):
        client_id = keyring_client.get("client_id") or client_id
        client_secret = keyring_client.get("client_secret") or client_secret
        redirect_uri = keyring_client.get("redirect_uri") or redirect_uri

    if GMAIL_CREDENTIALS_PATH.exists():
        try:
            with open(GMAIL_CREDENTIALS_PATH, "r", encoding="utf-8") as f:
                data = _extract_google_creds(json.load(f))
                client_id = data.get("client_id") or client_id
                client_secret = data.get("client_secret") or client_secret
                redirect_uri = data.get("redirect_uri") or redirect_uri
        except Exception as e:
            logger.warning(f"Could not parse {GMAIL_CREDENTIALS_PATH}: {e}")

    if not client_id:
        raise ValueError(
            "Gmail OAuth client credentials not found. Add your Google OAuth Client ID & Secret "
            "in Settings -> Connections -> Gmail Setup, or populate config/gmail_credentials.json."
        )

    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "scopes": DEFAULT_GMAIL_SCOPES
    }


def get_gmail_service_config() -> Dict[str, Any]:
    """
    Returns the service config dict formatted for run_oauth_flow().
    """
    creds = load_gmail_credentials()
    return {
        "name": GMAIL_SERVICE_NAME,
        "auth_url": creds["auth_url"],
        "token_url": creds["token_url"],
        "client_id": creds["client_id"],
        "client_secret": creds.get("client_secret"),
        "redirect_uri": creds["redirect_uri"],
        "scopes": creds["scopes"]
    }


def connect_gmail() -> Dict[str, Any]:
    """
    Executes the interactive OAuth authorization code flow and stores the token in keyring.
    """
    config = get_gmail_service_config()
    logger.info("Initiating Gmail OAuth authorization flow...")
    token = run_oauth_flow(config)
    return token


def get_stored_gmail_token() -> Optional[Dict[str, Any]]:
    """
    Retrieves stored Gmail OAuth token from OS keyring without raising exceptions.
    """
    return get_token(GMAIL_SERVICE_NAME)


def refresh_google_token() -> Optional[Dict[str, Any]]:
    """
    Uses the stored OAuth refresh_token to obtain a fresh access_token silently
    from Google's token endpoint and persists it back to OS keyring.
    """
    token = get_stored_gmail_token()
    if not isinstance(token, dict) or not token.get("refresh_token"):
        return None
    try:
        creds = load_gmail_credentials()
    except Exception:
        return None

    import urllib.parse
    import urllib.request

    payload = {
        "client_id": creds["client_id"],
        "refresh_token": token["refresh_token"],
        "grant_type": "refresh_token",
    }
    if creds.get("client_secret"):
        payload["client_secret"] = creds["client_secret"]

    encoded = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(creds["token_url"], data=encoded, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            refreshed = json.loads(resp.read().decode("utf-8"))
        if not refreshed.get("access_token"):
            return None
        updated = dict(token)
        updated.update(refreshed)
        # Preserve original refresh_token if Google omits it in refresh response
        if not updated.get("refresh_token"):
            updated["refresh_token"] = token["refresh_token"]
        save_token(GMAIL_SERVICE_NAME, updated)
        logger.info("Successfully refreshed Google OAuth access_token.")
        return updated
    except Exception as exc:
        logger.warning(f"Google OAuth token refresh failed: {exc}")
        return None


def revoke_gmail_token() -> None:
    """
    Deletes Gmail token from OS keyring.
    """
    delete_token(GMAIL_SERVICE_NAME)
