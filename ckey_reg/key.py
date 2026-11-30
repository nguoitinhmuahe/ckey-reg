"""Create and retrieve a CKEY.VN API key from an authenticated session.

Requires ckey_reg/state.json produced by hook.py (logged-in storage state).
Clicks "+ Tạo key mới" in the AI Console and captures the key from the
POST https://ckey.vn/ajax/user-api-keys response. Never writes the key to
the console log; appends it to a private file with an atomic replace.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chromedrv import open_chrome

HERE = Path(__file__).resolve().parent
STATE = Path(os.environ.get("CKEY_STATE", HERE / "state.json"))
KEYS_OUT = Path(os.environ.get("CKEY_KEYS_OUT", HERE / "keys.txt"))
DASH = os.environ.get("CKEY_DASH", "https://ckey.vn/api-ai-dashboard")
CREATE_URL = "https://ckey.vn/ajax/user-api-keys"
KEY_RE = re.compile(r"^sk-[0-9a-fA-F]{64}$")
KEY_MASK = lambda k: f"{k[:7]}...{k[-4:]}"

CLICK_JS = """() => {
    const btns = [...document.querySelectorAll('button')];
    const b = btns.find(x => (x.getAttribute('@click') || '').includes('createKey'))
           || btns.find(x => /tạo key|create key|new key|key mới|add key/i.test(x.textContent || ''));
    if (!b) return 'not_found';
    if (b.disabled) return 'disabled';
    b.click();
    return true;
}"""


def validate(key: str) -> bool:
    return isinstance(key, str) and bool(KEY_RE.match(key))


def load_existing() -> set[str]:
    try:
        return {ln.strip() for ln in KEYS_OUT.read_text(encoding="utf-8").splitlines()
                if ln.strip()}
    except OSError:
        return set()


def append_key(key: str, note: str) -> None:
    existing = load_existing()
    if key in existing:
        print(f"[key] already stored: {KEY_MASK(key)}")
        return
    KEYS_OUT.parent.mkdir(parents=True, exist_ok=True)
    line = f"{key}\t{note}\t{time.strftime('%Y-%m-%dT%H:%M:%S')}"
    tmp = KEYS_OUT.with_suffix(KEYS_OUT.suffix + ".tmp")
    body = "\n".join([*sorted(existing), line]) + "\n"
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, KEYS_OUT)
    print(f"[key] stored {KEY_MASK(key)} -> {KEYS_OUT}")


async def main() -> int:
    if not STATE.exists():
        print(f"[key] missing state file: {STATE}. Run hook.py first.")
        return 1
    note = os.environ.get("CKEY_KEYNOTE", "auto")

    browser = await open_chrome(headless=True)
    context = await browser.new_context(storage_state=str(STATE))
    page = await context.new_page()
    captured: dict = {}

    async def on_response(resp):
        if captured or CREATE_URL not in resp.url:
            return
        try:
            data = json.loads(await resp.text())
        except Exception:
            return
        if isinstance(data, dict) and data.get("api_key"):
            captured["api_key"] = data["api_key"]
            captured["id"] = data.get("id")

    page.on("response", on_response)
    try:
        await page.goto(DASH, wait_until="domcontentloaded", timeout=60000)
        await page.wait_for_timeout(2500)

        clicked = await page.evaluate(CLICK_JS)
        if clicked == "disabled":
            print("[key] create button disabled (max keys reached)")
            return 2
        if not clicked:
            print("[key] create button not found")
            return 2

        for _ in range(40):
            if captured:
                break
            await page.wait_for_timeout(250)
        if not captured:
            print("[key] no api_key captured from create response")
            return 3

        key = captured["api_key"]
        if not validate(key):
            print(f"[key] rejected unexpected key format (len={len(key)})")
            return 4
        append_key(key, note)
        print(f"[key] id={captured.get('id')} ok")
        return 0
    finally:
        await context.close()
        await browser.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
