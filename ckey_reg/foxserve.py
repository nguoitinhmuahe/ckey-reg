import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WS_FILE = HERE / ".camoufox_ws"


def _is_true(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def main() -> None:
    headless = _is_true(os.environ.get("CAMOUFOX_HEADLESS", "0"))
    WS_FILE.unlink(missing_ok=True)

    from fastfox import FAST_OPTS, STARTUP_PREFS

    opts = {**FAST_OPTS, "headless": headless, "firefox_user_prefs": dict(STARTUP_PREFS)}
    opts_path = Path(tempfile.gettempdir()) / "camoufox_server_opts.json"
    opts_path.write_text(json.dumps(opts), encoding="utf-8")
    code = (
        "import json\n"
        "from camoufox.server import launch_server\n"
        f"opts = json.load(open(r'{opts_path}', encoding='utf-8'))\n"
        "launch_server(**opts)\n"
    )
    proc = subprocess.Popen([sys.executable, "-u", "-c", code], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            print(line, end="", flush=True)
            match = re.search(r"ws://\S+", line)
            if match and not WS_FILE.exists():
                WS_FILE.write_text(json.dumps({"ws": match.group(0).rstrip(".,'\""),
                                                "headless": headless, "pid": proc.pid}),
                                   encoding="utf-8")
    except KeyboardInterrupt:
        pass
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        WS_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
