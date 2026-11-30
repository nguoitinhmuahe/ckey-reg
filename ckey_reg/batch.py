"""Batch orchestrator: rotate VPN region, run N accounts per IP, bounded concurrency.

Wraps reg.register_account. One VPN region is active at a time (ExpressVPN is a
single tunnel); within a region, `accs_per_ip` accounts are attempted, up to
`concurrent` at once. Turnstile failure on a region rotates to the next.
"""

from __future__ import annotations

import asyncio
import random
import subprocess
import time

import reg
import vpn


def kill_stale_browsers(log=None) -> int:
    """Kill leftover camoufox browsers (path contains 'camoufox') from earlier runs."""
    ps = ("$n=0; Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '*camoufox*' } "
          "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; $n++ }; $n")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        n = int(out or 0)
    except Exception:
        return 0
    if n and log:
        log(f"[batch] killed {n} stale camoufox process(es)")
    return n


class Config:
    def __init__(self, count=1, concurrent=1, accs_per_ip=1, headless=True,
                 ts_timeout=45.0, otp_timeout=180.0, regions=None):
        self.count = max(1, int(count))
        self.concurrent = max(1, int(concurrent))
        self.accs_per_ip = max(1, int(accs_per_ip))
        self.headless = bool(headless)
        self.ts_timeout = float(ts_timeout)
        self.otp_timeout = float(otp_timeout)
        self.regions = regions or []

    def as_dict(self) -> dict:
        return {"count": self.count, "concurrent": self.concurrent,
                "accs_per_ip": self.accs_per_ip, "headless": self.headless,
                "ts_timeout": self.ts_timeout, "otp_timeout": self.otp_timeout,
                "regions": self.regions}


class BatchState:
    def __init__(self):
        self.running = False
        self.stop = False
        self.started = None
        self.created = 0
        self.keys = 0
        self.errors = 0
        self.target = 0
        self.region = None
        self.ip = None
        self.workers = 0

    def as_dict(self) -> dict:
        return {"running": self.running, "started": self.started,
                "created": self.created, "keys": self.keys, "errors": self.errors,
                "target": self.target, "region": self.region, "ip": self.ip,
                "workers": self.workers}


async def run_batch(cfg: Config, state: BatchState, log) -> dict:
    reg.TS_TIMEOUT = cfg.ts_timeout
    reg.OTP_TIMEOUT = cfg.otp_timeout

    state.running = True
    state.stop = False
    state.started = time.strftime("%Y-%m-%dT%H:%M:%S")
    state.target = cfg.count
    state.created = 0
    state.keys = 0
    state.errors = 0

    regions = list(cfg.regions) or await asyncio.to_thread(vpn.pool)
    random.shuffle(regions)
    if not regions:
        state.running = False
        log("[batch] no vpn regions available")
        return state.as_dict()

    log(f"[batch] start count={cfg.count} concurrent={cfg.concurrent} "
        f"per_ip={cfg.accs_per_ip} headless={cfg.headless} regions={len(regions)}")

    await asyncio.to_thread(kill_stale_browsers, log)
    info = await asyncio.to_thread(vpn.prepare)
    sem = asyncio.Semaphore(cfg.concurrent)
    try:
        attempts = 0
        max_attempts = max(cfg.count * 4, cfg.count + 8)
        ri = 0
        while state.created < cfg.count and not state.stop and attempts < max_attempts:
            region = regions[ri % len(regions)]
            ri += 1
            ok = await asyncio.to_thread(vpn.connect, region, 90.0, 2, None)
            if not ok:
                log(f"[batch] vpn {region} connect failed -> next")
                continue
            ip = await asyncio.to_thread(vpn.current_ip)
            state.region = region
            state.ip = ip
            log(f"[batch] region={region} ip={ip}")

            batch_n = min(cfg.accs_per_ip, cfg.count - state.created)
            state.workers = batch_n

            shared = None
            try:
                shared = await reg.open_chrome(headless=cfg.headless)
            except Exception as e:
                log(f"[batch] shared browser open failed ({type(e).__name__}: {e}); per-acc browsers")

            async def one(idx: int) -> dict:
                async with sem:
                    if state.stop:
                        return {"rc": -1, "ok": False, "skipped": True}
                    ident = reg.gen_identity()
                    try:
                        return await reg.register_account(
                            ident, headless=cfg.headless, log=log,
                            cancel=lambda: state.stop, browser=shared)
                    except Exception as e:
                        log(f"[reg] {ident['username']} error: {type(e).__name__}: {str(e)[:120]}")
                        return {"rc": 3, "ok": False}

            log(f"[batch] {region}: launching {batch_n} account(s) "
                f"created={state.created}/{cfg.count}")
            try:
                results = await asyncio.gather(*(one(i) for i in range(batch_n)))
            finally:
                if shared is not None:
                    try:
                        await shared.close()
                    except Exception:
                        pass
            state.workers = 0
            attempts += batch_n

            got = 0
            for r in results:
                if r.get("skipped"):
                    continue
                if r.get("ok"):
                    state.created += 1
                    got += 1
                if r.get("key"):
                    state.keys += 1
                if r.get("rc") not in (0,):
                    state.errors += 1
            log(f"[batch] region={region} +{got} created={state.created}/{cfg.count} "
                f"keys={state.keys} errors={state.errors} "
                f"attempts={attempts}/{max_attempts}")
            if got == 0:
                log(f"[batch] {region} yielded 0 -> rotate region")
        if attempts >= max_attempts and state.created < cfg.count:
            log(f"[batch] attempt budget exhausted ({attempts}); "
                f"created {state.created}/{cfg.count}")
        log(f"[batch] finished created={state.created} keys={state.keys} "
            f"errors={state.errors} stopped={state.stop}")
    finally:
        await asyncio.to_thread(kill_stale_browsers, log)
        try:
            await asyncio.to_thread(vpn.restore, info)
        except Exception as e:
            log(f"[batch] vpn restore error: {type(e).__name__}: {e}")
        state.running = False
        state.workers = 0
    return state.as_dict()
