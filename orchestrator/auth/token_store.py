# ATLAS — Token Store Scaffolding
# Phase: 0
# Role: Manages secure credential storage & retrieval using OS Native Keyring
# Depends on: keyring (Python library)

import json
import logging
from typing import Optional
import keyring
import keyring.errors

SERVICE_NAMESPACE = "atlas"

logger = logging.getLogger(__name__)


def save_token(service: str, token: dict) -> None:
    """
    Persist a token dict for `service` in the OS keychain via the `keyring` package.
    """
    try:
        serialized = json.dumps(token)
        keyring.set_password(SERVICE_NAMESPACE, service, serialized)
        logger.info(f"Token saved for service: {service}")
    except Exception as e:
        logger.error(f"Failed to save token for {service}: {e}")
        raise


def get_token(service: str) -> Optional[dict]:
    """
    Return the stored token dict for `service`, or None if not connected.
    Must not raise exceptions if the service token does not exist.
    """
    try:
        stored_str = keyring.get_password(SERVICE_NAMESPACE, service)
        if not stored_str:
            return None
        return json.loads(stored_str)
    except (keyring.errors.KeyringError, json.JSONDecodeError, Exception) as e:
        logger.debug(f"No token retrieved for service '{service}': {e}")
        return None


def delete_token(service: str) -> None:
    """
    Remove the stored token for `service`. Must not raise if nothing was stored.
    """
    try:
        keyring.delete_password(SERVICE_NAMESPACE, service)
        logger.info(f"Token deleted for service: {service}")
    except (keyring.errors.PasswordDeleteError, keyring.errors.KeyringError, Exception) as e:
        logger.debug(f"Delete token call for '{service}' handled safely: {e}")
        pass
