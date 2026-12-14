# TELEGRAM.md — the Telegram escalation organ

The Numbat kernel's `ESCALATE_HUMAN` gate normally asks the terminal (`y/N`).
With `--telegram`, the owner's **Telegram** gets the command + verdicts with
inline **✅ APPROVE / ❌ DENY** buttons; **the tap (or the silence) decides**:

- ✅ APPROVE tap → the command runs (`escalate-allowed`)
- ❌ DENY tap → `escalate-denied`
- **Silence until the timeout (default 300 s) → auto-DENY.**

Everything is fail-closed: any missing piece, auth error, or send error
returns DENY, never an accidental approval. Built on TDLib's official tdjson
C interface — <https://core.telegram.org/tdlib> (td_json_client_create /
send / receive / execute / destroy resolved via dlsym at runtime).

```
./numbat --goal "..." --telegram
```

The terminal prompt stays the default; `--telegram` with the organ
unavailable prints a note and falls back to the terminal prompt.

---

## 1. The tdjson library

TDLib ships as a shared library exposing the JSON interface. Get it from the
official TDLib prebuilt releases, or build it yourself:
<https://core.telegram.org/tdlib/docs/building.html>.

Expected filename per OS (what `telegram.c` dlopens by default):

| OS      | default name      |
|---------|-------------------|
| Windows | `tdjson.dll`      |
| Linux   | `libtdjson.so` (also tries `libtdjson.so.1` for versioned distro builds) |

If the file lives somewhere the loader does not search, set:

```sh
export NUMBAT_TDJSON=/path/to/libtdjson.so      # Linux
set NUMBAT_TDJSON=C:\bots\td\tdjson.dll         # Windows
```

Windows note: `tdjson.dll` needs its own dependencies (e.g. the TDLib-built
`pthread`/`zlib` DLLs) on `PATH` next to it or the load fails; the failure
message says exactly what was tried.

## 2. api_id / api_hash (my.telegram.org)

1. Log in at <https://my.telegram.org> → **API development tools**.
2. Create an app; copy the **api_id** (number) and **api_hash** (string).

```sh
export NUMBAT_TG_API_ID=123456
export NUMBAT_TG_API_HASH=0123456789abcdef0123456789abcdef
```

## 3. Bot token + chat id

- Create the bot with **@BotFather** → `/newbot`; copy the token
  (`123456789:AA...`).
- Chat id: DM the bot once from your account, then read the chat id (e.g.
  via `@userinfobot`, or from `getUpdates`'s `message.chat.id` — positive
  for a private chat).

```sh
export NUMBAT_TG_TOKEN=123456789:AA-your-botfather-token
export NUMBAT_TG_CHAT_ID=987654321
```

## 4. The auth flow (what happens on the first escalation)

Per ask, the organ creates a fresh TDLib client (database directory `tdlib`,
relative to the kernel's cwd; no message database, no secret chats):

1. `setTdlibParameters` (api_id/api_hash, device `numbat`).
2. `authorizationStateWaitEncryptionKey` → `checkDatabaseEncryptionKey`.
3. `authorizationStateWaitPhoneNumber`/`WaitCode` →
   `checkAuthenticationBotToken` with the BotFather token.
4. `authorizationStateReady` → the escalation is sent.

Fail-closed behaviour: `authorizationStateLogOut`/`Closed`/`Closing`, any
TDLib `error` (bad api_id, `ACCESS_TOKEN_INVALID`, chat not found), or an
authorization timeout (20 s) — all print the reason plus the exact missing
shopping list, destroy the client, and return DENY. The client is always
destroyed before `telegram_ask` returns; the escalation wait itself honours
its timeout with silence = DENY.

First run creates a small `tdlib/` session directory — keep it out of any
committed tree.

## 5. Credentials never live in the repo

**Env only.** `NUMBAT_TG_TOKEN`, `NUMBAT_TG_API_ID`, `NUMBAT_TG_API_HASH`,
`NUMBAT_TG_CHAT_ID` must never appear in any committed file, ledger, or
screenshot. The code reads them from the process environment at ask time and
prints only the last two digits' worth of nothing — no token ever lands in
the ledger or stdout. Rotate via BotFather if one ever leaks.

## 6. Tests (honest, offline)

`./selftest.sh` builds `test_telegram`, which unit-tests the pure JSON
payload builders (`tg_build_auth_params`, `tg_build_send_message`,
`tg_build_answer_callback`): valid JSON, correct `@type` fields, inline
keyboard structure, base64 callback data (`YXBwcm92ZQ==` / `ZGVueQ==` —
tdjson encodes `bytes` as base64), and malformed input (empty/NULL/hostile
commands) still producing valid JSON. The live path is owner-gated: without
tdjson it prints `SKIP: tdjson not present` and asserts `telegram_ask`
fails closed; with credentials present it still does not page the owner.

## 7. Build

```sh
# Linux
gcc -O2 -Wall -o numbat *.c -lcurl -ljson-c -ldl
# Windows (MinGW; dlopen shim uses LoadLibraryA, no -ldl needed)
gcc -O2 -Wall -o numbat.exe *.c -lcurl -ljson-c
```
