# CKEY.VN registration helper

Automates account creation + API key retrieval on https://ckey.vn, with a local
web control panel for batches and key management.

## Web control panel

```powershell
python ckey_reg/webui.py
# open http://127.0.0.1:8765
```

Panel features:
- **Batch run**: số acc, chạy song song (`concurrent`), **acc / 1 IP** (hết số này
  thì xoay VPN region), Turnstile timeout, headless on/off, Bắt đầu / Dừng.
- **Retry theo region**: acc fail KHÔNG tính vào chỉ tiêu; region nào ra 0 acc thì
  xoay region khác và thử tiếp, tới khi đủ `count` hoặc hết ngân sách
  (`count*4` lần thử).
- **Stats**: đã tạo, key, lỗi, đang chạy, region + IP hiện tại.
- **Console**: log trực tiếp qua SSE.
- **Log HTML**: nút `Log HTML` (hoặc `/api/logs`) — trang log tô màu, tự refresh 3s.
  Log cũng ghi ra file `ckey_reg/logs/panel_YYYYMMDD.log`; bản thô: `/api/logs/raw`.
- **Tài khoản**: email / username / password, copy password.
- **API Keys**: mask, Hiện/Ẩn, Copy, Xoá.
- **Tạo key cho session hiện tại**: dùng `state.json`.

Env: `CKEY_WEB_PORT` (default 8765), `CKEY_WEB_HOST` (default 127.0.0.1).

## Full auto (register + key), CLI

```powershell
$env:CKEY_HEADLESS='0'; $env:CKEY_VPN_TRIES='8'; $env:CKEY_TS_TIMEOUT='150'
python ckey_reg/reg.py
```

Flow:
1. `vpn.prepare()` — temporarily disables ExpressVPN split tunnel / Network Lock.
2. Rotate ExpressVPN region, then open `/register`.
3. Wait out Cloudflare Turnstile (managed challenge, 5-150 s; clicks the widget if
   a checkbox appears). If it never solves, rotate to the next region.
4. `POST /ajax/auth type=register_send_otp` with the Turnstile token.
5. Poll the catch-all mailbox `$CKEY_MAIL_WORKER/?to=<email>` for the 6-digit OTP.
6. Refresh Turnstile (`resetTurnstile`) for a **new** token, then
   `POST /ajax/auth type=register` (tokens are single-use).
7. Save `state.json`, append `accounts.txt`.
8. Click **+ Tạo key mới / Create new key** on the AI console, capture the key from
   `POST /ajax/user-api-keys`, append `keys.txt`.
9. `vpn.restore()` — return the VPN to its pre-run state.

Exit codes: `0` ok, `2` turnstile unsolved on every region, `3` otp timeout,
`4` register rejected, `5` key step failed, `1` other.

## Key only (existing session)

```powershell
python ckey_reg/key.py
```

Uses `ckey_reg/state.json` to create + collect one key. Key is validated
(`sk-` + 64 hex) and appended to `ckey_reg/keys.txt` (TSV: key, note, timestamp).
Only a masked form is printed.

## Manual register (legacy)

```powershell
python ckey_reg/hook.py
```

Opens a visible browser; you register by hand, then Enter saves `state.json`.

## Env

```text
CKEY_HEADLESS=0|1        headful or headless (default 1)
CKEY_VPN_TRIES=8         region attempts before giving up
CKEY_TS_TIMEOUT=150      seconds to wait for Turnstile per region
CKEY_OTP_TIMEOUT=180     seconds to wait for the OTP mail
CKEY_MAIL_WORKER         required, mail worker URL (set in ckey_reg/.env)
CKEY_MAIL_DOMAIN         required, catch-all mail domain (set in ckey_reg/.env)
CKEY_PASSWORD            account password (required, set in ckey_reg/.env)
CKEY_REFERRAL            optional referral code
CKEY_PROXY               optional single proxy server for the context
VPN_REGIONS              optional comma list to restrict regions
CKEY_KEYS_OUT, CKEY_ACCOUNTS_OUT, CKEY_STATE   output paths
```

## Requirements

Bundled: `fastfox.py`, `chromedrv.py`, `foxserve.py` (Camoufox adapter), `vpn.py`
(ExpressVPN control). Python environment provides `camoufox` and `playwright`.
ExpressVPN control uses `C:\Program Files\ExpressVPN\expressvpnctl.exe`.

## Notes

- Turnstile here is IP-sensitive: the same browser solves it from some VPN regions
  and stalls on others, so region rotation is required.
- `state.json`, `info.json`, `keys.txt`, `accounts.txt`, `.camoufox_ws` are
  gitignored. `state.json` holds login cookies — never share or commit it.
