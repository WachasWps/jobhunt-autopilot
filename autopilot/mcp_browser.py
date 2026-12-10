#!/usr/bin/env python3
"""Sync wrapper around the official MCP Python SDK, talking to the SAME browser-mcp (Agent360) server
Claude Code uses, so it drives your real Chrome with your real logged-in sessions. Spawning it
independently gives this its own tab group (the same isolation Agent360 gives concurrent Claude
sessions), not a separate browser or profile. Needs the venv at .venv (pip install -r requirements.txt)
and Node (npx) on PATH.

    from mcp_browser import Browser
    with Browser() as b:
        b.navigate('https://example.com')
        rows = b.js('(() => [...document.querySelectorAll("a")].map(a => a.href))()')

Every browser-mcp tool answers with a JSON text envelope ({"ok":..., "result":...} or
{"content":...}). call() returns that raw text; call_json(), navigate(), js() and page_text() unwrap
it. Reading the raw envelope as page text was the bug that made the social job see 0-1 posts per run
from Nov 4 to Nov 11.
"""
import asyncio, json, os, queue, re, sys, threading, time, traceback

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = StdioServerParameters(command='npx', args=['-y', '@agent360/browser-mcp@1.30.3'], env=None)
SERVER_LOG = os.path.join(__import__('tempfile').gettempdir(), 'autopilot-browser-mcp.log')  # its chatter stays out of local-run.log


def run_and_exit(fn):
    """Run a script's main, then end the process with os._exit.

    The MCP stdio client leaves a non-daemon asyncio worker thread behind when the session fails to start (for example
    when the network is down and npx cannot fetch browser-mcp). A normal exit then waits on that thread forever, the
    launchd wrapper never returns, and its lock blocks every later run (this hung for 4 days from Dec 5 2026).
    Callers save their state inside main, so skipping interpreter cleanup loses nothing.
    """
    code = 0
    try:
        fn()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException:
        traceback.print_exc()
        code = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


class PageError(RuntimeError):
    """The page did not answer (Chrome timed out, script blocked). Never page content."""


class Browser:
    """Runs the asyncio MCP session on a background thread so callers stay plain sync Python."""

    def __init__(self):
        self._q_in = queue.Queue()
        self._q_out = queue.Queue()
        self._n = 0  # id of the latest call, so a late answer to a timed-out call is never read as the next one's
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._thread.start()
        try:
            _, ok, err = self._q_out.get(timeout=90)
        except queue.Empty:
            ok, err = False, 'no answer in 90 s (network down, or npx could not fetch the server)'
        if not ok:
            self._q_in.put((0, '__stop__', None))
            raise RuntimeError(f'browser-mcp failed to start: {err}')
        return self

    def __exit__(self, *exc):
        try:
            for t in self.call_json('browser_list_tabs', {}, timeout=10).get('tabs', []):
                if t.get('id') is not None:
                    self.call('browser_close_tab', {'tab_id': t['id']}, timeout=10)
        except Exception:
            pass  # best effort; the session ending cleans up its own tab group regardless
        self._q_in.put((0, '__stop__', None))
        self._thread.join(timeout=15)

    def call(self, tool, args=None, timeout=90):
        self._n += 1
        self._q_in.put((self._n, tool, args or {}))
        end = time.time() + timeout
        while True:
            n, ok, result = self._q_out.get(timeout=max(0.1, end - time.time()))
            if n in (self._n, -1):  # -1 = the whole session died
                break
        if not ok:
            raise RuntimeError(f'{tool} failed: {result}')
        return result

    def call_json(self, tool, args=None, timeout=90):
        raw = self.call(tool, args, timeout)
        try:
            return json.loads(raw)
        except Exception:
            return {'raw': raw}

    def navigate(self, url):
        r = self.call_json('browser_navigate', {'url': url}, timeout=60)
        # A page still loading from a previous step answers 'navigation-in-progress' (Nov 29: one stuck load then
        # failed LinkedIn, X and Reddit in a row). Stop the load, wait, retry.
        for _ in range(3):
            if r.get('error') != 'navigation-in-progress':
                break
            try:
                self.call_json('browser_execute_script', {'code': '(() => { window.stop(); return 1; })()'}, timeout=15)
            except Exception:
                pass
            time.sleep(5)
            r = self.call_json('browser_navigate', {'url': url}, timeout=60)
        # 'navigation-unconfirmed' = the tab moved but the extension couldn't confirm the load (LinkedIn's SPA
        # does this); the caller checks the page itself, so only hard failures raise.
        if r.get('ok') is False and r.get('error') != 'navigation-unconfirmed':
            raise RuntimeError(f"navigate failed: {r.get('error') or r}")
        return r

    def js(self, code, timeout=90):
        """Run a JS expression in the page and return its value (unwrapped, JSON-decoded if it's a string)."""
        r = self.call_json('browser_execute_script', {'code': code}, timeout)
        if r.get('ok') is False:
            raise PageError(f"script failed: {r.get('error') or r}")
        # A timeout comes back as plain text ("Error: Command timed out after 30000ms: execute_script"), not as JSON.
        # Read as page content it failed 15 Easy Apply jobs in a row on Dec 2 and skipped the captcha check.
        # A script that ran fine but returns nothing (a click, an untick) is also reported as an error: that one is None.
        if re.search(r'empty/undefined CDP response: \{"result":\{"type":"undefined"', str(r.get('raw', ''))):
            return None
        if str(r.get('raw', '')).startswith('Error:'):
            raise PageError(r['raw'][:150])
        val = r.get('result', r.get('raw'))
        if isinstance(val, str):
            try:
                return json.loads(val)
            except Exception:
                return val
        return val

    def page_text(self, max_chars=6000):
        r = self.call_json('browser_get_page_content', {'format': 'text', 'max_chars': max_chars})
        return r.get('content') or r.get('raw') or ''

    def _run(self):
        asyncio.run(self._main())

    async def _main(self):
        errlog = open(SERVER_LOG, 'a')
        try:
            async with stdio_client(SERVER, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    self._q_out.put((0, True, None))
                    while True:
                        n, tool, args = await asyncio.get_running_loop().run_in_executor(None, self._q_in.get)
                        if tool == '__stop__':
                            return
                        try:
                            r = await session.call_tool(tool, args)
                            self._q_out.put((n, True, '\n'.join(c.text for c in r.content if hasattr(c, 'text'))))
                        except Exception as e:
                            self._q_out.put((n, False, str(e)))
        except Exception as e:
            self._q_out.put((-1, False, str(e)))
        finally:
            errlog.close()
