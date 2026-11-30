import asyncio
import json
import os
import time
from pathlib import Path
from urllib.parse import urlparse

from chromedrv import open_chrome

HERE = Path(__file__).resolve().parent
STATE = HERE / "state.json"
INFO = HERE / "info.json"
URL = os.environ.get("CKEY_URL", "https://ckey.vn/register")
ALLOWED_HOST = "ckey.vn"


def validate_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {ALLOWED_HOST, f"www.{ALLOWED_HOST}"}:
        raise ValueError("CKEY_URL must use https://ckey.vn")


async def main():
    validate_url(URL)
    browser = await open_chrome(headless=False)
    context = await browser.new_context()
    page = await context.new_page()
    try:
        await page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        print(f"[ckey] opened: {URL}")
        print("[ckey] Complete registration, email verification, CAPTCHA, and API-key creation manually.")
        print("[ckey] Return to Profile, confirm API key visible, then press Enter here.")
        await asyncio.to_thread(input)
        await context.storage_state(path=str(STATE))
        info = {
            "saved_at": time.time(),
            "url": page.url,
            "title": await page.title(),
            "cookies": len(await context.cookies()),
            "state_file": str(STATE),
            "note": "API key remains in the browser profile; not logged or scraped.",
        }
        INFO.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(info, ensure_ascii=False))
    finally:
        await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
