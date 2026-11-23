"""Shared Google OAuth plumbing for (a) signing in to Daywell and (b) linking Gmail inboxes."""
import json
import os

from backend.app import config

# We run on http://127.0.0.1 in development, which oauthlib refuses unless told otherwise.
# In production (https) this flag is simply unused.
os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")


class OAuthNotConfigured(Exception):
    pass


def client_id() -> str:
    if not config.GOOGLE_CLIENT_SECRETS.exists():
        raise OAuthNotConfigured(
            f"Google OAuth client file not found at {config.GOOGLE_CLIENT_SECRETS}. "
            "Create an OAuth client (Web application) in Google Cloud Console and save its JSON there."
        )
    data = json.loads(config.GOOGLE_CLIENT_SECRETS.read_text())
    return (data.get("web") or data.get("installed"))["client_id"]


def build_flow(scopes: list[str], redirect_uri: str, state: str | None = None):
    from google_auth_oauthlib.flow import Flow

    client_id()  # raises OAuthNotConfigured with a helpful message if the file is missing
    return Flow.from_client_secrets_file(
        str(config.GOOGLE_CLIENT_SECRETS), scopes=scopes, redirect_uri=redirect_uri,
        state=state, autogenerate_code_verifier=True,
    )
