"""The plugin on core's Plugins page, served from this tree, with its generated settings.

The real server: the fixture server's Plugins page lists only its own made-up plugins.
Screenshots go to $SHOTS_DIR when it is set, else to the test's tmp dir.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from agentctl_core.testing import plugins
from agentctl_core.testing.web import ServerProcess

TREE = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.e2e


def test_the_plugins_page_shows_it_with_its_settings(tmp_path: Path) -> None:
    from agentctl_core.testing import browser
    from playwright.sync_api import expect

    shots = Path(os.environ.get("SHOTS_DIR") or tmp_path)
    shots.mkdir(parents=True, exist_ok=True)
    home = plugins.home_with(TREE)
    cookies = None
    with (
        ServerProcess(env={"ACTL_HOME": str(home)}) as server,
        browser.shared_browsers(),
    ):
        for size in ("DESKTOP", "PHONE"):
            for scheme in ("light", "dark"):
                viewport = getattr(browser, size)
                with browser.browser_page(viewport=viewport, color_scheme=scheme) as page:
                    watch = browser.watch_console(page)
                    if cookies is None:  # the pairing link is good once
                        browser.paired_page(server, page)
                        cookies = page.context.cookies()
                    else:
                        page.context.add_cookies(cookies)
                    page.goto(server.url + "app/plugins")
                    row = page.locator("section[data-plugin='notify-hooks']")
                    expect(row).to_have_attribute("data-state", "ok")
                    expect(row).to_contain_text("Notification hooks")
                    name = f"{size.lower()}-{scheme}"
                    row.scroll_into_view_if_needed()
                    page.screenshot(path=shots / f"plugins-{name}.png", full_page=True)
                    row.get_by_role("link", name="Settings").click()
                    part = page.locator('.setting-part[data-owner="notify-hooks"]')
                    expect(part).to_be_in_viewport()
                    gap = part.get_by_label("Gap per agent and kind (s)", exact=True)
                    expect(gap).to_have_value("10")
                    expect(part.get_by_label("ntfy: time limit (s)", exact=True)).to_have_value("5")
                    expect(part).not_to_contain_text("desktop.command")
                    page.screenshot(path=shots / f"settings-{name}.png")
                    browser.assert_clean(watch)
