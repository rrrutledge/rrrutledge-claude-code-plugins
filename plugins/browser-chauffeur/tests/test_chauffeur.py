"""chauffeur.py across two persistent browsers: the regular one, and the one that
identifies itself as an agent to a listed site. Run with `python -m pytest`.

Each browser is a stand-in HTTP server answering the DevTools endpoints the
script uses.
"""

import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "browser-chauffeur" / "templates"))
import chauffeur as c  # noqa: E402

SITE = "amazon.com"
PLAIN = "Mozilla/5.0 Edg/158.0.0.0"


class FakeBrowser:
    def __init__(self, tabs, user_agent=PLAIN):
        self.tabs = list(tabs)
        self.user_agent = user_agent
        self.answers = True
        browser = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if not browser.answers:
                    self.send_error(500)
                    return
                body = "{}"
                if self.path == "/json/version":
                    body = json.dumps({"Browser": "Edg/158", "User-Agent": browser.user_agent})
                elif self.path == "/json" and browser.tabs is not None:
                    body = json.dumps([{"id": t, "type": "page", "url": "u", "title": "t"} for t in browser.tabs])
                elif self.path.startswith("/json/close/"):
                    browser.tabs.remove(self.path.rsplit("/", 1)[1])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *args):
                pass

        # Windows tries ::1 first for localhost, and waits 2 s when it is refused.
        class Server(ThreadingHTTPServer):
            address_family = socket.AF_INET6

        self.server = Server(("::1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(c, "CHAUFFEUR_DIR", tmp_path)
    monkeypatch.setattr(c, "TABS_DIR", tmp_path / "tabs")
    monkeypatch.setattr(c, "AGENT_NAME", "TestAgent (runs on a test)")
    monkeypatch.setenv("CLAUDE_PID", str(os.getpid()))
    return tmp_path


@pytest.fixture
def browsers(home):
    regular = FakeBrowser(["A1", "A2"])
    labeled = FakeBrowser(["B1", "B2"], f"{PLAIN} Agent/{c.AGENT_NAME}")
    c.save_state(1, regular.port, "p")
    c.save_state(2, labeled.port, "p", SITE)
    yield regular, labeled
    for b in (regular, labeled):
        b.server.shutdown()
        b.server.server_close()


def own(target_id):
    rec = c.record_for(target_id, os.getpid())
    rec.write(url="u", title="t")
    an_hour_ago = time.time() - 3600
    os.utime(rec.path, (an_hour_ago, an_hour_ago))
    return rec.path


def test_sweeping_one_browser_keeps_the_other_browsers_tab_records(browsers):
    regular, labeled = browsers
    kept, gone = own("B1"), own("C9")
    c.sweep_tabs(regular.port)
    assert kept.exists()
    assert not gone.exists()


def test_sweep_keeps_records_it_cannot_place_while_a_browser_is_silent(browsers):
    regular, labeled = browsers
    record = own("B1")
    labeled.answers = False
    c.sweep_tabs(regular.port)
    assert record.exists()


def test_close_owned_closes_this_sessions_tabs_in_both_browsers(browsers):
    regular, labeled = browsers
    records = [own("A1"), own("B1")]
    c.close_owned_tabs()
    assert regular.tabs == ["A2"]
    assert labeled.tabs == ["B2"]
    assert not any(r.exists() for r in records)


def test_close_owned_leaves_each_browsers_last_page(browsers):
    regular, labeled = browsers
    labeled.tabs = ["B1"]
    own("B1")
    c.close_owned_tabs()
    assert labeled.tabs == ["B1"]


def test_hung_tab_closes_in_the_browser_that_holds_it(browsers, capsys):
    regular, labeled = browsers
    own("B1")
    c.hung_tab_owners(["B1"])
    assert capsys.readouterr().out.count("CLOSED") == 1
    assert labeled.tabs == ["B2"]
    assert regular.tabs == ["A1", "A2"]


def test_hung_tab_still_closes_while_the_other_browser_is_silent(browsers, capsys):
    regular, labeled = browsers
    labeled.answers = False
    c.hung_tab_owners(["A1", "B1"])
    out = capsys.readouterr().out
    assert regular.tabs == ["A2"]
    assert "NOT CLOSED B1" in out


def test_another_program_on_a_saved_port_reads_as_silent(browsers, monkeypatch):
    regular, labeled = browsers
    record = own("B1")
    monkeypatch.setattr(labeled, "tabs", None)
    c.sweep_tabs(regular.port)
    assert record.exists()


def test_site_browser_is_reused_only_when_it_reports_the_agent(browsers, capsys):
    regular, labeled = browsers
    assert c.run_persistent("about:blank", SITE) == 0
    assert f"PORT={labeled.port}" in capsys.readouterr().out
    labeled.user_agent = PLAIN
    assert c.run_persistent("about:blank", SITE) == 1
    assert "PORT=" not in capsys.readouterr().out


def test_site_browser_needs_an_agent_name(home, monkeypatch, capsys):
    monkeypatch.setattr(c, "AGENT_NAME", "")
    monkeypatch.setattr(c, "launch_browser", lambda *a: pytest.fail("launched without a name"))
    assert c.run_persistent("about:blank", SITE) == 1
    assert "BROWSER_CHAUFFEUR_AGENT" in capsys.readouterr().err


@pytest.fixture
def launched(home, monkeypatch):
    commands = []

    class Proc:
        pid = 1

    monkeypatch.setattr(c.subprocess, "Popen", lambda cmd: commands.append(cmd) or Proc())
    return commands


def resolver_rules(command):
    switches = [a for a in command if a.startswith("--host-resolver-rules=")]
    assert len(switches) == 1  # Chromium reads only the last of several
    return switches[0].split("=", 1)[1].split(", ")


@pytest.mark.parametrize("site", [None, SITE])
def test_every_launch_blocks_a_site_that_bans_automation(launched, tmp_path, site):
    c.launch_browser(9999, "about:blank", str(tmp_path / "p"), site)
    rules = resolver_rules(launched[0])
    for host in ("linkedin.com", "lnkd.in"):
        for form in (host, f"*.{host}", f"{host}.", f"*.{host}."):
            assert f"MAP {form} ~NOTFOUND" in rules


def test_every_unlabeled_launch_blocks_the_site(launched, tmp_path):
    c.launch_browser(9999, "about:blank", str(tmp_path / "p"))
    rules = resolver_rules(launched[0])
    for form in ("amazon.com", "*.amazon.com", "amazon.com.", "*.amazon.com."):
        assert f"MAP {form} ~NOTFOUND" in rules
    for form in ("aws.amazon.com", "*.aws.amazon.com", "aws.amazon.com.", "*.aws.amazon.com."):
        assert f"EXCLUDE {form}" in rules
    assert not any(a.startswith("--user-agent=") for a in launched[0])


def test_the_labeled_launch_names_the_agent_and_reaches_the_site(launched, tmp_path):
    c.launch_browser(9999, "about:blank", str(tmp_path / "p"), SITE)
    agent = next(a for a in launched[0] if a.startswith("--user-agent="))
    assert agent.endswith(" Agent/TestAgent (runs on a test)")
    assert "Chrome/" in agent
    assert not any("amazon.com" in rule for rule in resolver_rules(launched[0]))
