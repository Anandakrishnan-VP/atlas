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
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send"
]


def load_gmail_credentials() -> Dict[str, Any]:
    """
    Loads Gmail client ID and secret from config/gmail_credentials.json,
    falling back to environment variables.
    """
    client_id = os.environ.get("GMAIL_CLIENT_ID")
    client_secret = os.environ.get("GMAIL_CLIENT_SECRET")
    redirect_uri = os.environ.get("GMAIL_REDIRECT_URI", "http://localhost:8080/oauth2callback")

    if GMAIL_CREDENTIALS_PATH.exists():
        try:
            with open(GMAIL_CREDENTIALS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                client_id = data.get("client_id", client_id)
                client_secret = data.get("client_secret", client_secret)
                redirect_uri = data.get("redirect_uri", redirect_uri)
        except Exception as e:
            logger.warning(f"Could not parse {GMAIL_CREDENTIALS_PATH}: {e}")

    if not client_id:
        raise ValueError(
            "Gmail OAuth client credentials not found. Please populate config/gmail_credentials.json "
            "or set GMAIL_CLIENT_ID environment variable."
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


def revoke_gmail_token() -> None:
    """
    Deletes Gmail token from OS keyring.
    """
    delete_token(GMAIL_SERVICE_NAME)
