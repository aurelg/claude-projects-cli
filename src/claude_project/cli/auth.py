"""Auth CLI commands: login, status, logout."""

from __future__ import annotations

import asyncio

import typer

from claude_project.auth.config import clear_session, get_org_id, get_session_key, set_session
from claude_project.auth.cookies import extract_session_key_browser
from claude_project.cli import handle_errors
from claude_project.client.api import ClaudeAPIClient
from claude_project.exceptions import AuthError
from claude_project.output import console, render

app = typer.Typer(help="Manage authentication.")


@app.command()
@handle_errors
def login(
    cookie: str | None = typer.Option(None, help="Manually provide sessionKey cookie value"),
    json_mode: bool = typer.Option(False, "--json", "-j", help="JSON output"),
):
    """Login via browser (default) or by providing a cookie manually."""

    async def _run():
        if cookie:
            session_key = cookie
        else:
            console.print("Opening browser to claude.ai for login...")
            console.print("[dim]Log in if needed — the cookie will be captured automatically.[/dim]")
            session_key = await extract_session_key_browser()

        set_session(session_key)
        async with ClaudeAPIClient(session_key) as client:
            data = await client.bootstrap()
            account = data.get("account", {})
            memberships = account.get("memberships", [])
            org_name = ""
            if memberships:
                org = memberships[0].get("organization", {})
                org_name = org.get("name", "")
            return {
                "status": "authenticated",
                "email": account.get("email_address", ""),
                "org": org_name,
                "org_id": client._org_id,
            }

    result = asyncio.run(_run())
    render(result, json_mode=json_mode, title="Login Successful")


@app.command()
@handle_errors
def status(
    offline: bool = typer.Option(
        False, "--offline", help="Only check for stored credentials; skip live validation"
    ),
    json_mode: bool = typer.Option(False, "--json", "-j", help="JSON output"),
):
    """Show current authentication status.

    By default this validates the stored session against the API so it can tell
    an expired session apart from a working one. Use --offline to skip the
    network call and just report whether credentials are stored locally.
    """
    session_key = get_session_key()
    masked = (
        session_key[:8] + "..." + session_key[-4:]
        if session_key and len(session_key) > 12
        else "***"
    )

    if not session_key:
        render({"status": "not authenticated"}, json_mode=json_mode, title="Auth Status")
        raise typer.Exit(2)

    if offline:
        render(
            {"status": "stored", "org_id": get_org_id() or "unknown", "session_key": masked},
            json_mode=json_mode,
            title="Auth Status",
        )
        return

    async def _validate():
        async with ClaudeAPIClient(session_key) as client:
            # Gate on an endpoint that actually rejects bad sessions. /api/bootstrap
            # returns 200 with a null account even when the session is invalid, so
            # it can't detect expiry; the org projects endpoint returns 401/403.
            await client.list_projects(limit=1)
            # Session is valid; enrich the report with account details.
            account = (await client.bootstrap()).get("account") or {}
            memberships = account.get("memberships", [])
            org_name = ""
            if memberships:
                org_name = memberships[0].get("organization", {}).get("name", "")
            return {
                "status": "authenticated",
                "email": account.get("email_address", ""),
                "org": org_name,
                "org_id": client._org_id,
                "session_key": masked,
            }

    try:
        result = asyncio.run(_validate())
    except AuthError:
        render(
            {"status": "expired", "session_key": masked},
            json_mode=json_mode,
            title="Auth Status",
        )
        raise typer.Exit(2)

    render(result, json_mode=json_mode, title="Auth Status")


@app.command()
@handle_errors
def logout(
    json_mode: bool = typer.Option(False, "--json", "-j", help="JSON output"),
):
    """Clear stored credentials."""
    clear_session()
    result = {"status": "logged out"}
    render(result, json_mode=json_mode, title="Logout")
