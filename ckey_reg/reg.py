"""CKEY.VN automated registration + API key creation.

Flow (headless or headful, against https://ckey.vn):
  1. random identity + mailbox <name>@$CKEY_MAIL_DOMAIN (catch-all worker)
  2. open /register, wait out Cloudflare Turnstile (can take minutes), click the
     widget if a checkbox appears
  3. POST /ajax/auth type=register_send_otp
  4. poll $CKEY_MAIL_WORKER/?to=<email> for the 6-digit OTP
  5. POST /ajax/auth type=register with the same token the page would reuse
  6. create API key via POST /ajax/user-api-keys

Cloudflare handling mirrors the working tokenharbor engine: drop the CF
challenge CSP on document routes, poll turnstile state, click the widget's
checkbox, reload once if stuck. Turnstile here is slow but does succeed, so the
default budget is generous.

Note: page.evaluate runs in an isolated world, so page JS globals are invisible;
work is injected as main-world <script> tags and results are read from DOM data
attributes. The Turnstile token itself is read from the hidden input.

Exit codes: 0 ok, 2 turnstile timeout, 3 otp timeout, 4 register failed,
5 key failed, 1 config/other error.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import string
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from chromedrv import open_chrome  # noqa: E402
import vpn  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REGISTER_URL = "https://ckey.vn/register"
DASH_URL = "https://ckey.vn/api-ai-dashboard"
CREATE_URL = "https://ckey.vn/ajax/user-api-keys"
def _load_env() -> None:
    p = HERE / ".env"
    if not p.exists():
        return
    for ln in p.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#") and "=" in ln:
            k, v = ln.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


_load_env()
MAIL_WORKER = os.environ.get("CKEY_MAIL_WORKER", "").rstrip("/")
MAIL_DOMAIN = os.environ.get("CKEY_MAIL_DOMAIN", "")
PASSWORD = os.environ.get("CKEY_PASSWORD", "")
KEYS_OUT = Path(os.environ.get("CKEY_KEYS_OUT", HERE / "keys.txt"))
ACCOUNTS_OUT = Path(os.environ.get("CKEY_ACCOUNTS_OUT", HERE / "accounts.txt"))
HEADLESS = os.environ.get("CKEY_HEADLESS", "1") not in ("0", "false", "no")
PROXY_SERVER = (os.environ.get("CKEY_PROXY") or "").strip()
TS_TIMEOUT = float(os.environ.get("CKEY_TS_TIMEOUT", "180"))
OTP_TIMEOUT = float(os.environ.get("CKEY_OTP_TIMEOUT", "180"))
VPN_TRIES = int(os.environ.get("CKEY_VPN_TRIES", "8"))
VPN_REGIONS = [r.strip() for r in (os.environ.get("VPN_REGIONS") or "").split(",") if r.strip()]
KEY_RE = re.compile(r"^sk-[0-9a-fA-F]{64}$")
OTP_RE = re.compile(r"\b(\d{6})\b")
KEY_MASK = lambda k: f"{k[:7]}...{k[-4:]}"

CF_IFRAME = 'iframe[src*="challenges.cloudflare.com"]'
CF_CSP_DROP = ("content-security-policy", "content-security-policy-report-only")

# read the real widget state from the page's own function, in the main world
TS_SYNC_JS = """
(() => {
  const ds = document.documentElement.dataset;
  try {
    const tok = (typeof getTurnstileToken === 'function') ? (getTurnstileToken() || '') : '';
    ds.tsToken = tok;
    const box = document.getElementById('turnstile-register');
    const ifr = (box && box.shadowRoot ? box.shadowRoot.querySelector('iframe') : null)
             || document.querySelector('iframe[src*="challenges.cloudflare.com"]')
             || (box && box.querySelector ? box.querySelector('iframe') : null);
    let state = 'absent';
    if (tok && tok.length > 20) state = 'solved';
    else if (ifr || (box && box.childElementCount > 0)) state = 'pending';
    ds.tsState = state;
  } catch (e) {
    ds.tsState = 'unknown';
    ds.tsToken = '';
  }
})();
"""

AUTH_JS = """
(async () => {
  const ds = document.documentElement.dataset;
  const payload = PAYLOAD;
  payload.bi = (window._q7 ? window._q7() : '');
  const body = new URLSearchParams();
  for (const k of Object.keys(payload)) body.append(k, payload[k] == null ? '' : payload[k]);
  try {
    const r = await fetch('/ajax/auth', {method: 'POST', credentials: 'include', body});
    ds.authResult = JSON.stringify({status: r.status, json: await r.json()});
  } catch (e) {
    ds.authResult = JSON.stringify({error: String(e)});
  }
})();
"""

RESET_JS = "try { document.documentElement.dataset.authResult = ''; } catch(e) {}"

CLICK_JS = """() => {
    const btns = [...document.querySelectorAll('button')];
    const b = btns.find(x => (x.getAttribute('@click') || '').includes('createKey'))
           || btns.find(x => /tạo key|create key|new key|key mới|add key/i.test(x.textContent || ''));
    if (!b) return 'not_found';
    if (b.disabled) return 'disabled';
    b.click();
    return true;
}"""

RESET_TS_JS = """
(() => {
  try { if (typeof resetTurnstile === 'function') resetTurnstile(); } catch (e) {}
})();
"""


def rand(n: int) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def gen_identity() -> dict:
    u = rand(10)
    return {
        "name": "User " + u[:6],
        "username": "u" + u,
        "password": PASSWORD,
        "referral": os.environ.get("CKEY_REFERRAL", ""),
        "email": f"{u}@{MAIL_DOMAIN}",
    }


async def strip_cf_csp(context) -> None:
    async def _route(route):
        req = route.request
        if req.resource_type == "document":
            try:
                resp = await route.fetch()
                headers = {k: v for k, v in resp.headers.items()
                           if k.lower() not in CF_CSP_DROP}
                await route.fulfill(response=resp, headers=headers)
                return
            except Exception:
                pass
        try:
            await route.continue_()
        except Exception:
            pass

    for pat in ("https://challenges.cloudflare.com/**",
                "http://challenges.cloudflare.com/**"):
        await context.route(pat, _route)


async def cf_state(page) -> tuple[str, str]:
    try:
        await page.add_script_tag(content=TS_SYNC_JS)
        st = await page.evaluate("() => document.documentElement.dataset.tsState || 'unknown'")
        tok = await page.evaluate("() => document.documentElement.dataset.tsToken || ''")
        return st, tok
    except Exception:
        return "unknown", ""


async def click_turnstile(page) -> bool:
    try:
        fl = page.frame_locator(CF_IFRAME)
        for sel in ('input[type="checkbox"]', 'label', '#challenge-stage',
                    'div.cb-c', 'span.ctp-checkbox-label'):
            loc = fl.locator(sel)
            try:
                if await loc.count():
                    await loc.first.click(timeout=2000, force=True)
                    return True
            except Exception:
                pass
    except Exception:
        pass
    try:
        el = await page.query_selector(CF_IFRAME)
        if el:
            box = await el.bounding_box()
            if box:
                await page.mouse.click(box["x"] + 28, box["y"] + box["height"] / 2)
                return True
    except Exception:
        pass
    return False


async def wait_cf_clear(page, name: str, timeout: float, cancel=None) -> str:
    end = time.monotonic() + timeout
    last_click = 0.0
    last_log = 0.0
    start = time.monotonic()
    while time.monotonic() < end:
        if cancel and cancel():
            return "cancelled"
        st, _tok = await cf_state(page)
        if st == "solved":
            return st
        now = time.monotonic()
        if st == "pending" and now - last_click > 6:
            last_click = now
            if await click_turnstile(page):
                print(f"[cf] {name} click turnstile checkbox")
        if now - last_log > 15:
            last_log = now
            print(f"[cf] {name} state={st} elapsed={int(now - start)}s")
        await page.wait_for_timeout(300)
    return "timeout"


async def fresh_token(page, old: str, timeout: float) -> str | None:
    try:
        await page.add_script_tag(content=RESET_TS_JS)
    except Exception:
        return None
    end = time.monotonic() + timeout
    last_click = 0.0
    while time.monotonic() < end:
        st, tok = await cf_state(page)
        if st == "solved" and tok and tok != old:
            return tok
        now = time.monotonic()
        if st == "pending" and now - last_click > 6:
            last_click = now
            await click_turnstile(page)
        await page.wait_for_timeout(300)
    return None


def fetch_mail(email: str) -> str:
    url = f"{MAIL_WORKER}?to={email}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = r.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if isinstance(data, dict):
        return str(data.get("body") or data.get("text") or data.get("html") or raw)
    if isinstance(data, list) and data:
        item = data[-1]
        if isinstance(item, dict):
            return str(item.get("body") or item.get("text") or item.get("html") or item)
    return raw


def extract_otp(body: str) -> str | None:
    stripped = re.sub(r"#(?:[0-9a-fA-F]{3,8})", "", body)
    stripped = re.sub(r"https?://\S+", "", stripped)
    for m in OTP_RE.finditer(stripped):
        code = m.group(1)
        if not code.startswith("0" * 6):
            return code
    return None


async def wait_otp(email: str, timeout: float) -> str | None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            code = extract_otp(await asyncio.to_thread(fetch_mail, email))
            if code:
                return code
        except Exception:
            pass
        await asyncio.sleep(1)
    return None


def append(path: Path, line: str) -> None:
    existing = []
    try:
        existing = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        pass
    if line in existing:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join([*existing, line]) + "\n", encoding="utf-8")
    os.replace(tmp, path)


async def run_auth(page, payload: dict, timeout: float) -> dict:
    await page.evaluate(RESET_JS)
    js = AUTH_JS.replace("PAYLOAD", json.dumps(payload))
    await page.add_script_tag(content=js)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        raw = await page.evaluate(
            "() => document.documentElement.dataset.authResult || ''")
        if raw:
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return {"error": "bad_result", "raw": raw[:300]}
        await page.wait_for_timeout(500)
    return {"error": "timeout"}


async def register_account(ident: dict, *, headless: bool | None = None, log=None,
                           cancel=None, browser=None) -> dict:
    """Run the full register + key flow for one identity. Returns a result dict.

    Pass `browser` to share one Camoufox process across accounts (one context each);
    otherwise a private browser is opened and closed here.
    """
    say = log or (lambda m: print(m))
    hl = HEADLESS if headless is None else headless
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    out = {"ok": False, "rc": 1, "email": ident["email"], "username": ident["username"],
           "password": ident["password"], "key": None, "key_id": None, "region": None}
    say(f"[reg] {ident['username']} <{ident['email']}>")

    own_browser = browser is None
    if own_browser:
        browser = await open_chrome(headless=hl)
    ctx_kw = {}
    if PROXY_SERVER:
        ctx_kw["proxy"] = {"server": PROXY_SERVER}
        say(f"[reg] proxy {PROXY_SERVER}")
    context = await browser.new_context(**ctx_kw)
    await strip_cf_csp(context)
    page = await context.new_page()
    keys = []

    async def on_resp(r):
        if CREATE_URL in r.url:
            try:
                body = json.loads(await r.text())
            except Exception:
                return
            if isinstance(body, dict) and body.get("api_key"):
                keys.append(body)

    page.on("response", on_resp)
    try:
        await page.goto(REGISTER_URL, wait_until="domcontentloaded", timeout=60000)
        try:
            await page.bring_to_front()
        except Exception:
            pass
        say(f"[reg] {ident['username']} waiting turnstile (up to {int(TS_TIMEOUT)}s)...")

        st = await wait_cf_clear(page, ident["username"], TS_TIMEOUT, cancel)
        if st == "cancelled":
            out["rc"] = -1
            out["skipped"] = True
            return out
        if st != "solved":
            say(f"[reg] turnstile not solved ({st})")
            out["rc"] = 2
            return out
        _st, token = await cf_state(page)
        if not token or len(token) < 20:
            say("[reg] turnstile token missing")
            out["rc"] = 2
            return out
        say(f"[reg] turnstile solved ({len(token)} chars)")

        base = {
            "name": ident["name"],
            "email": ident["email"],
            "username": ident["username"],
            "password": ident["password"],
            "referral": ident.get("referral", ""),
        }
        send = await run_auth(page, {"type": "register_send_otp", "turnstile_token": token, **base}, 60)
        inner = send.get("json") or {}
        if inner.get("step") != "otp":
            say(f"[reg] send_otp rejected: {send}")
            out["rc"] = 4
            return out

        otp = await wait_otp(ident["email"], OTP_TIMEOUT)
        if not otp:
            say("[reg] otp timeout")
            out["rc"] = 3
            return out
        say(f"[reg] otp {otp[:2]}****")

        token2 = await fresh_token(page, token, TS_TIMEOUT)
        if not token2:
            say("[reg] no fresh turnstile token for verify")
            out["rc"] = 2
            return out
        say(f"[reg] fresh turnstile token ({len(token2)} chars)")
        reg = await run_auth(page, {"type": "register", "otp": otp, "turnstile_token": token2, **base}, 60)
        inner = reg.get("json") or {}
        if inner.get("status") != "success":
            (HERE / "_debug.json").write_text(
                json.dumps({"send": send, "reg": reg}, ensure_ascii=False, indent=1),
                encoding="utf-8")
            say(f"[reg] register failed: {reg}")
            out["rc"] = 4
            return out

        await context.storage_state(path=str(HERE / "state.json"))
        append(ACCOUNTS_OUT, f"{ident['email']}\t{ident['username']}\t{ident['password']}\t{ts}")
        say(f"[reg] account created {ident['username']}")
        out["ok"] = True
        out["created"] = ts

        await page.goto(DASH_URL, wait_until="domcontentloaded", timeout=60000)
        clicked = "not_found"
        for _ in range(40):
            clicked = await page.evaluate(CLICK_JS)
            if clicked != "not_found":
                break
            await page.wait_for_timeout(250)
        if clicked is not True:
            say(f"[reg] create-key button: {clicked}")
            out["rc"] = 5
            return out

        for _ in range(40):
            if keys:
                break
            await page.wait_for_timeout(250)
        if not keys:
            say("[reg] no api_key captured")
            out["rc"] = 5
            return out

        key = keys[0]["api_key"]
        if not KEY_RE.match(key):
            say(f"[reg] bad key format len={len(key)}")
            out["rc"] = 5
            return out
        append(KEYS_OUT, f"{key}\t{ident['email']}\t{ts}")
        out["key"] = key
        out["key_id"] = keys[0].get("id")
        out["rc"] = 0
        say(f"[reg] OK {ident['username']} key={KEY_MASK(key)} id={out['key_id']}")
        return out
    finally:
        try:
            await context.close()
        except Exception:
            pass
        if own_browser:
            try:
                await browser.close()
            except Exception:
                pass


async def register_one() -> int:
    res = await register_account(gen_identity())
    return res["rc"]


async def main() -> int:
    count = int(os.environ.get("CKEY_COUNT", "1"))
    worst = 0
    info = vpn.prepare()
    try:
        for i in range(count):
            try:
                rc = await register_with_rotation()
            except Exception as e:
                print(f"[reg] run {i+1} error: {type(e).__name__}: {e}")
                rc = 1
            worst = max(worst, rc)
            if count > 1 and i + 1 < count:
                await asyncio.sleep(2)
    finally:
        try:
            vpn.restore(info)
        except Exception as e:
            print(f"[reg] vpn restore error: {type(e).__name__}: {e}")
    return worst


async def register_with_rotation() -> int:
    regions = VPN_REGIONS or vpn.pool()
    random.shuffle(regions)
    if not regions:
        print("[reg] no vpn regions available")
        return 1
    last_ip = None
    for n, region in enumerate(regions[:VPN_TRIES], 1):
        ok = await asyncio.to_thread(vpn.connect, region, 90.0, 2, last_ip)
        if not ok:
            print(f"[reg] vpn {region} connect failed ({n}/{VPN_TRIES})")
            continue
        ip = await asyncio.to_thread(vpn.current_ip)
        print(f"[reg] vpn {region} ip={ip} ({n}/{VPN_TRIES})")
        rc = await register_one()
        if rc != 2:
            return rc
        last_ip = ip
        print(f"[reg] turnstile failed on {region} -> rotate vpn")
    print("[reg] all vpn regions exhausted")
    return 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))