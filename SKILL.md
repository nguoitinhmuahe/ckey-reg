# Registration Source Builder

Use this skill when building a new registration source/provider without mixing it with gateway work.

## Scope

Build a provider adapter for an authorized service. Keep CAPTCHA, email verification, payment, and final account submission manual unless the provider explicitly permits automation. Do not bypass anti-abuse controls, fingerprinting, rate limits, or identity checks.

Return phrase: `quay lai reg-source`.

## Repository layout

- Existing registration engine: `main.py`
- Browser wrapper: `chromedrv.py`
- Camoufox launcher: `fastfox.py`, `foxserve.py`
- Mail adapters: `tempmail.py`, `mailtm.py`
- VPN control: `vpn.py`
- Registration logs: `logs/`
- Private outputs: `tokens.txt`, `accounts.txt`, `accounts.db`
- Public mirror: `github/`
- Manual browser hook: `ckey_reg/hook.py`

New provider code belongs in a new folder:

```text
reg_sources/<provider>/
  __init__.py
  adapter.py
  README.md
  config.example.json
```

Provider secrets stay in `.env` or environment variables. Never commit them.

## Adapter contract

Implement the smallest provider-specific surface:

```python
class Provider:
    name = "provider"

    async def open_signup(self, page): ...
    async def create_mailbox(self): ...
    async def wait_verification(self, mailbox, timeout): ...
    async def collect_result(self, page): ...
```

Return structured data:

```python
{
    "ok": True,
    "email": "...",
    "account_id": "...",
    "token": "...",
    "reason": "...",
}
```

Never log passwords, cookies, API keys, access tokens, or full verification URLs.

## Manual browser flow

1. Open visible Camoufox.
2. Navigate to provider signup.
3. Operator completes signup and CAPTCHA manually.
4. Operator completes email verification manually or the approved mailbox adapter polls it.
5. Press Enter in terminal.
6. Collect only explicitly authorized result fields.
7. Validate result before writing outputs.
8. Append atomically to private output files.

`ckey_reg/hook.py` already demonstrates browser open, Enter checkpoint, storage-state save, and metadata capture. Do not commit its `state.json` or `info.json`.

## Configuration

Use environment variables:

```text
REG_PROVIDER=<provider>
REG_APPEND=1
REG_COUNT=1
REG_CONCURRENT=1
REG_NET=express|v6|direct
REG_HEADLESS=0
REG_MANUAL=1
<PROVIDER>_URL=...
<PROVIDER>_DOMAIN=...
<PROVIDER>_API_KEY=...
```

Default to one account per run, visible browser, append mode, no concurrency. Increase only after a successful manual test.

## Data validation

At trust boundaries:

- Validate HTTPS URL and allowed host.
- Validate email syntax and provider domain.
- Validate token presence, length, and expected prefix.
- Reject HTML, error JSON, and placeholder values as tokens.
- Redact secrets in logs.
- Write files with UTF-8 and atomic replace.
- Deduplicate by account ID or token hash.

## Testing

Leave one runnable check:

```powershell
cd D:\Desktop\m
python -m py_compile reg_sources\<provider>\adapter.py
python -c "from reg_sources.<provider>.adapter import Provider; print(Provider.name)"
```

Test order:

1. Import and compile.
2. Open provider page.
3. Manual signup with one account.
4. Verify result fields.
5. Verify append behavior.
6. Verify restart does not delete old outputs.
7. Verify secret scan.

## Public hygiene

Before copying to `github/`:

```powershell
git grep -ni -E "nestproxy|NESTPROXY|api[_-]?key|token|password|cookie" -- .
```

Review matches manually. Public code must contain placeholders only. Private domains, mail identifiers, proxy integrations, account files, tokens, cookies, and history never go public.

## Separation from gateway

Do not edit `nine_gate.py`, `gate_boot.py`, `gate_front.py`, or live gateway environment while building a provider. Use separate commits. Do not restart the front door for registration changes.

Gateway handoff remains `skills/gateway-test/SKILL.md`.

## Failure handling

Record provider errors by category:

- `signup_page_unavailable`
- `captcha_manual_required`
- `email_timeout`
- `verification_failed`
- `token_missing`
- `provider_rate_limited`
- `network_failed`

Honor provider retry guidance. Stop on repeated anti-abuse responses. Do not rotate identities to evade a provider block.

## Handoff checklist

- Provider name and signup URL recorded.
- Terms and API rules checked.
- Mail method selected.
- Manual versus automated steps explicit.
- Output schema fixed.
- Secrets excluded.
- One-account test passed.
- Public scan passed.
- Commit isolated from gateway changes.
