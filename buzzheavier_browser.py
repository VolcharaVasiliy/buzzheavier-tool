#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Browser verification for Buzzheavier downloads.

Buzzheavier sits behind a Cloudflare "Verify you are human" check that a plain
HTTP client cannot pass. When the tool hits that check, this module opens a
small browser window (Edge WebView2 through pywebview) on the file page. The
user ticks the box once, and the window then asks the site for the download
link from inside the verified browser and hands it back, together with the
browser's cookies and user agent so later requests can reuse the clearance.

The browser runs in its own process because pywebview must own the main thread,
which Tkinter already uses in the GUI. The browser profile is kept on disk, so
the clearance survives between files and between runs until Cloudflare expires
it; while it is valid, the window opens and closes again without any input.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time

HELPER_FLAG = "--browser-verify-helper"
VERIFY_TIMEOUT_SECONDS = 300
WINDOW_TITLE = "Buzzheavier - verify you are human"

_resolve_lock = threading.Lock()


def profile_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    path = os.path.join(base, "BuzzheavierToolGUI", "browser-profile")
    os.makedirs(path, exist_ok=True)
    return path


def is_available():
    try:
        import webview  # noqa: F401
    except Exception:
        return False
    return True


def _helper_command():
    if getattr(sys, "frozen", False):
        # The frozen GUI executable handles HELPER_FLAG itself (see buzzheavier_gui.py).
        return [sys.executable, HELPER_FLAG]
    return [sys.executable, os.path.abspath(__file__), HELPER_FLAG]


def resolve_in_browser(file_id, site_host, log=None):
    """Return {"redirect": url, "user_agent": str, "cookies": [...]} or raise RuntimeError."""
    if not is_available():
        raise RuntimeError(
            "Buzzheavier is asking for a 'verify you are human' check, and the browser "
            "component needed to show it is missing. Install it with: python -m pip install pywebview"
        )

    with _resolve_lock:
        fd, result_path = tempfile.mkstemp(prefix="bh-verify-", suffix=".json")
        os.close(fd)
        try:
            request = {
                "file_id": file_id,
                "site_host": site_host,
                "profile_dir": profile_dir(),
                "result_path": result_path,
            }
            if log:
                log("Opening verification window for {0}. Tick the box if one appears.".format(file_id))
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                _helper_command() + [json.dumps(request)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            try:
                proc.wait(timeout=VERIFY_TIMEOUT_SECONDS + 30)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise RuntimeError("Verification window timed out.")

            try:
                with open(result_path, "r", encoding="utf-8") as fh:
                    result = json.load(fh)
            except Exception:
                raise RuntimeError("Verification window closed without a result (exit code {0}).".format(proc.returncode))
        finally:
            try:
                os.remove(result_path)
            except OSError:
                pass

    if not result.get("redirect"):
        raise RuntimeError(result.get("error") or "Verification did not return a download link.")
    return result


# ---------------------------------------------------------------------------
# Helper process (runs pywebview)
# ---------------------------------------------------------------------------

_STATE_JS = r"""
(function () {
  var t = document.title || "";
  var challenge = /just a moment|attention required|verify you are human/i.test(t)
    || !!document.querySelector('script[src*="/cdn-cgi/challenge-platform/"]')
    || !!document.getElementById('challenge-form');
  var nav = (performance.getEntriesByType && performance.getEntriesByType('navigation')[0]) || {};
  var body = (document.body && document.body.innerText) || '';
  var gone = /returned to the void|recovering this file|file (was )?not found|file (has )?expired|has been deleted|no longer available/i.test(body);
  var hasToken = /download\?t=/.test(document.documentElement.outerHTML);
  return JSON.stringify({challenge: challenge, ready: document.readyState === 'complete', ua: navigator.userAgent,
    status: nav.responseStatus || 0, gone: gone, hasToken: hasToken});
})()
"""

# Runs inside the verified page. It asks the site for the download link the same
# way the page's own Download button does (htmx request, HX-Redirect response).
_RESOLVE_START_JS = r"""
(function () {
  var fileId = %(file_id)s;
  window.__bhResolve = null;
  var html = document.documentElement.outerHTML;
  var m = html.match(/download\?t=([^"'&\\#]+)/);
  function attempt(alt) {
    var q = [];
    if (m) q.push('t=' + m[1]);
    if (alt) q.push('alt=true');
    var url = '/' + encodeURIComponent(fileId) + '/download' + (q.length ? '?' + q.join('&') : '');
    return fetch(url, {
      credentials: 'include',
      redirect: 'manual',
      headers: {'hx-request': 'true', 'hx-current-url': location.href}
    }).then(function (r) {
      return {status: r.status, type: r.type, redirect: r.headers.get('hx-redirect') || r.headers.get('location') || ''};
    });
  }
  function good(res) {
    if (!res.redirect) return false;
    try {
      var u = new URL(res.redirect, location.href);
      return u.hostname !== 'fafda.to' && u.pathname.indexOf('/d/') === 0;
    } catch (e) { return false; }
  }
  var tries = [];
  attempt(false).then(function (a) {
    tries.push(a);
    if (good(a)) return a;
    return attempt(true).then(function (b) { tries.push(b); return good(b) ? b : null; });
  }).then(function (hit) {
    window.__bhResolve = {done: true, redirect: hit ? new URL(hit.redirect, location.href).href : '', tries: tries};
  }).catch(function (e) {
    window.__bhResolve = {done: true, redirect: '', error: String(e), tries: tries};
  });
  return 'started';
})()
"""

_RESOLVE_POLL_JS = "JSON.stringify(window.__bhResolve || {done: false})"


def _js_json(window, script):
    raw = window.evaluate_js(script)
    if isinstance(raw, str):
        return json.loads(raw)
    return raw or {}


def _cookies_to_dicts(window):
    out = []
    try:
        jar = window.get_cookies() or []
    except Exception:
        return out
    for cookie in jar:
        try:
            items = cookie.items()
        except AttributeError:
            continue
        for name, morsel in items:
            out.append({
                "name": name,
                "value": morsel.value,
                "domain": morsel.get("domain") or "",
                "path": morsel.get("path") or "/",
            })
    return out


def _helper_worker(window, request, state):
    file_id = request["file_id"]
    deadline = time.time() + VERIFY_TIMEOUT_SECONDS
    last_error = "Timed out waiting for verification."
    resolve_started_at = None
    user_agent = ""
    failed_attempts = 0

    while time.time() < deadline and not state["closed"]:
        time.sleep(0.6)
        try:
            page = _js_json(window, _STATE_JS)
        except Exception as exc:
            last_error = "Page not ready: {0}".format(exc)
            continue
        user_agent = page.get("ua") or user_agent
        if page.get("challenge") or not page.get("ready"):
            resolve_started_at = None
            continue

        if page.get("gone") or page.get("status") in (404, 410):
            last_error = "Buzzheavier says this file no longer exists (expired or deleted)."
            state["result"] = {"error": last_error, "gone": True}
            break

        try:
            if resolve_started_at is None:
                window.evaluate_js(_RESOLVE_START_JS % {"file_id": json.dumps(file_id)})
                resolve_started_at = time.time()
                continue
            result = _js_json(window, _RESOLVE_POLL_JS)
        except Exception as exc:
            last_error = "Could not ask the page for a link: {0}".format(exc)
            resolve_started_at = None
            continue

        if not result.get("done"):
            if time.time() - resolve_started_at > 30:
                resolve_started_at = None
            continue

        if result.get("redirect"):
            state["result"] = {
                "redirect": result["redirect"],
                "user_agent": user_agent,
                "cookies": _cookies_to_dicts(window),
            }
            break

        tries = result.get("tries") or []
        last_error = result.get("error") or "Site returned no download link ({0}).".format(
            ", ".join("HTTP {0}".format(t.get("status")) for t in tries) or "no response"
        )
        failed_attempts += 1
        if failed_attempts >= 3 and not page.get("hasToken"):
            # Verified page with no download link on it: nothing more the user can do here.
            last_error = "The file page has no download link ({0}). It may have expired or been removed.".format(last_error)
            break
        # Leave the window up so the user can finish any extra step on the page,
        # then try again a little later.
        time.sleep(3)
        resolve_started_at = None

    if state["result"] is None:
        state["result"] = {"error": "Closed before verification finished." if state["closed"] else last_error}
    try:
        window.destroy()
    except Exception:
        pass


def helper_main(argv):
    request = json.loads(argv[0])
    result_path = request["result_path"]
    state = {"closed": False, "result": None}
    try:
        import webview

        url = "https://{0}/{1}".format(request["site_host"], request["file_id"])
        window = webview.create_window(WINDOW_TITLE, url, width=560, height=720, on_top=True)
        window.events.closed += lambda *a: state.__setitem__("closed", True)
        webview.start(
            _helper_worker,
            (window, request, state),
            private_mode=False,
            storage_path=request["profile_dir"],
        )
    except Exception as exc:
        state["result"] = {"error": "Verification window failed: {0}".format(exc)}
    with open(result_path, "w", encoding="utf-8") as fh:
        json.dump(state["result"] or {"error": "Closed before verification finished."}, fh)
    # The worker thread may still be waiting on the closed window; do not wait for it.
    os._exit(0)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == HELPER_FLAG:
        helper_main(sys.argv[2:])
    print("This module is used by buzzheavier_gui.py and buzzheavier_tool.py.")
