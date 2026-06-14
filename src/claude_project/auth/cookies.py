"""Extract sessionKey from Claude.ai via a persistent Playwright Chrome profile."""

from __future__ import annotations

import asyncio

from claude_project.auth.config import CONFIG_DIR
from claude_project.exceptions import AuthError

# Dedicated Chrome profile owned by this CLI, kept out of the user's real Chrome
# profile so there's no lock conflict (no need to quit Chrome) and no risk of
# corrupting it. Persisting it across runs means Cloudflare's clearance cookie
# and the login session stick around: the user logs in once, and subsequent
# logins are instant because the session is reused.
_PROFILE_DIR = CONFIG_DIR / "chrome-profile"


async def extract_session_key_browser() -> str:
    """Launch real Chrome with a persistent profile, wait for login, return sessionKey.

    A throwaway browser context trips Cloudflare's bot check (the "Verifying you
    are human" loop that never resolves) because it advertises automation. Using
    the real Chrome binary with a persistent user-data-dir and the automation
    flags stripped makes the session indistinguishable from a normal browser, so
    the challenge passes and any prior login/clearance is reused.
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        raise AuthError(
            "Browser login requires playwright. Install with:\n"
            "  pipx inject claude-project playwright && playwright install chromium\n"
            "Or use manual cookie: claude-project auth login --cookie <sessionKey>"
        )

    _PROFILE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)

    # Strip the flags Cloudflare keys on to detect automation. Removing
    # --enable-automation drops navigator.webdriver and the "controlled by
    # automated test software" banner.
    anti_bot_args = ["--disable-blink-features=AutomationControlled"]
    ignore_default = ["--enable-automation"]

    async with async_playwright() as p:
        context = None
        last_err: Exception | None = None
        # Prefer the real system Chrome; fall back to bundled chromium.
        for launch_kwargs in ({"channel": "chrome"}, {}):
            try:
                context = await p.chromium.launch_persistent_context(
                    str(_PROFILE_DIR),
                    headless=False,
                    args=anti_bot_args,
                    ignore_default_args=ignore_default,
                    **launch_kwargs,
                )
                break
            except Exception as e:  # noqa: BLE001 - try next launch strategy
                last_err = e

        if context is None:
            raise AuthError(
                f"Could not launch browser: {last_err}\n"
                "Run: playwright install chromium"
            )

        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://claude.ai/login")

            # Poll cookies until sessionKey appears (already logged in, or the
            # user completes login in the window), with a generous timeout.
            session_key = None
            for _ in range(600):  # 5 minutes max
                for cookie in await context.cookies("https://claude.ai"):
                    if cookie["name"] == "sessionKey" and cookie["value"]:
                        session_key = cookie["value"]
                        break
                if session_key:
                    break
                await asyncio.sleep(0.5)
        finally:
            await context.close()

        if not session_key:
            raise AuthError("Timed out waiting for login. No sessionKey cookie found.")

        return session_key
