import os
"""Optional development QA only. Requires Playwright and Chromium."""

from playwright.sync_api import sync_playwright
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from functools import partial
from threading import Thread
from pathlib import Path
import json

folder = Path("../btc-review")
folder.mkdir(exist_ok=True)
server = ThreadingHTTPServer(
    ("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory="docs")
)
Thread(target=server.serve_forever, daemon=True).start()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.getenv("CHROME"), args=["--no-sandbox"])
    for w in (360, 1280):
        ctx = b.new_context(
            viewport=dict(width=w, height=850),
            permissions=["clipboard-read", "clipboard-write"],
        )
        tab = ctx.new_page()
        tab.goto("http://127.0.0.1:" + str(server.server_port))
        tab.wait_for_selector("#copy:enabled", timeout=4000)
        assert tab.evaluate("document.documentElement.scrollWidth") <= w
        tab.screenshot(path=folder / f"{w}.png", full_page=True)
        assert "Generated" in tab.inner_text("#times") and "SGT" in tab.inner_text("#times")
        assert tab.evaluate("""() => {
          const real=Date.now,end=Date.parse(record.expected_end_utc);
          const probe={...record,health:'UPDATING',generated_utc:record.expected_end_utc};
          try {return [899000,900000].map(ms=>{Date.now=()=>end+ms;return safe(probe).health})}
          finally{Date.now=real}
        }""")==["UPDATING","DATA_STALE"]
        print(w,"grace +14:59 and +15:00 passed")
        tab.focus("#copy")
        tab.keyboard.press("Enter")
        tab.wait_for_function(
            "document.querySelector('#status').textContent.startsWith('Copied')"
        )
        packet = tab.evaluate("navigator.clipboard.readText()")
        data = json.loads(packet[packet.index("{") :])
        assert (
            data["copied_sgt"]
            and data["proof"] == json.load(open("docs/verdict.json"))["proof"]
        )
        tab.evaluate("navigator.clipboard.writeText=()=>Promise.reject();true")
        tab.click("#copy")
        tab.wait_for_selector("#manual:visible")
        tab.evaluate(
            'Date.now=()=>new Date().getTime()+14400000;document.querySelector("#copy").click()'
        )
        assert (
            tab.is_disabled("#copy")
            and not tab.inner_text("#proof")
            and not tab.input_value("#manual")
        )
        tab.reload()
        tab.wait_for_selector("#copy:enabled")
        ctx.set_offline(True)
        tab.wait_for_function('document.querySelector("#copy").disabled')
        assert tab.inner_text("#buy") == "Unavailable"
        print(w, "width, keyboard, clipboard, fallback, expiry, offline passed")
        ctx.close()
    b.close()
