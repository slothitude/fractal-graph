#!/usr/bin/env bash
# livefire.sh — M7 live-fire, OWNER-gated (SPEC-37).
#
# The script NEVER talks to Telegram itself and NEVER prints a credential.
# It walks the owner through the M7 sequence step by step; every step asks
# y/N and aborts clean on anything else:
#
#   step 1  (auto-runs on y)  build + run tdjson_smoke — the REAL vendored
#          tdjson is loaded, all five entry points, zero credentials
#   step 2  (auto-runs on y)  verify the credentials EXIST in ~/.env
#          (NUMBAT_TG_TOKEN / NUMBAT_TG_API_ID / NUMBAT_TG_API_HASH) —
#          presence only, values are never read into this script
#   step 3  (print on y)      the exact numbat-telegramd start command
#   step 4  (print on y)      the exact console --bind-chat command
#   step 5  (print on y)      the exact kernel escalate command
#   step 6  (print on y)      the tap + typed-phrase instructions
#
#   ./livefire.sh            the gated walkthrough
#   ./livefire.sh --dry-run  print the whole walkthrough, run nothing,
#                            prompt nothing (safe anywhere, offline)
#
# HOST LAW: the kernel is POSIX-only (runner.c = fork + /bin/sh) and
# tgdclient speaks AF_UNIX only — so steps 3-5 must run on ONE POSIX host
# (Lappy). On Windows this script still proves step 1 (the daemon-side
# tdjson seam against the vendored tdjson.dll) and prints the Lappy commands.
set -u
cd "$(dirname "$0")"

DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1
if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; then
    sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
fi

uname_s=$(uname -s)
case "$uname_s" in
    MINGW*|MSYS*|CYGWIN*) HOSTKIND=windows;;
    *) HOSTKIND=posix;;
esac

FAIL=0
ask() { # ask "<question>" — 1 only on an explicit y/Y (dry-run: never)
    [ "$DRY" -eq 1 ] && return 1
    printf '%s [y/N] ' "$1"
    read -r ans
    [ "$ans" = "y" ] || [ "$ans" = "Y" ]
}
step() { echo; echo "==== $1 ===="; }
abort() { echo "ABORT: $1"; exit 1; }

echo "M7 LIVE FIRE — one real escalation, tapped end to end."
echo "This script sends nothing. Steps 3-6 print commands; YOU run them."
echo "Every gate answers N (or anything but y) -> clean abort."
[ "$HOSTKIND" = windows ] && \
    echo "NOTE: this is the Windows host — the kernel (steps 4-5) is POSIX-only,"
    echo "      so the daemon/kernel pair runs on Lappy; step 1 still proves the"
    echo "      Windows tdjson seam."

# ------------------------------------------------ step 1: the tdjson seam
step "Step 1/6 — verify tdjson loads (credential-free smoke)"
if [ "$DRY" -eq 1 ]; then
    echo "(dry-run) would build ./tdjson_smoke and run it against the vendored tdjson"
    case "$HOSTKIND" in
        windows) echo "(dry-run) NUMBAT_TDJSON=<pwd>/vendor/tdjson/tdjson.dll ./tdjson_smoke.exe <same path>";;
        *) echo "(dry-run) NUMBAT_TDJSON=<pwd>/vendor/tdjson/libtdjson.so ./tdjson_smoke <same path>";;
    esac
    echo "(dry-run) SUCCESS: 'loaded: all five tdjson entry points resolved' + the TDLib version line"
else
    if [ ! -x ./tdjson_smoke ] && [ ! -x ./tdjson_smoke.exe ]; then
        echo "(building tdjson_smoke — tg_ops_dl.c needs no json-c)"
        case "$uname_s" in
            MINGW*|MSYS*|CYGWIN*) gcc -O2 -Wall -o tdjson_smoke.exe tg_ops_dl.c tdjson_smoke.c || FAIL=1;;
            *) gcc -O2 -Wall -o tdjson_smoke tg_ops_dl.c tdjson_smoke.c -ldl || FAIL=1;;
        esac
        [ "$FAIL" -eq 0 ] || abort "tdjson_smoke build failed"
    fi
    VEND=""
    if [ "$HOSTKIND" = windows ]; then
        [ -f vendor/tdjson/tdjson.dll ] && VEND="$(pwd -W)/vendor/tdjson/tdjson.dll"
        SMOKE=./tdjson_smoke.exe
    else
        [ -f vendor/tdjson/libtdjson.so ] && VEND="$(pwd)/vendor/tdjson/libtdjson.so"
        [ -z "$VEND" ] && [ -f vendor/tdjson/libtdjson.so.1 ] && \
            VEND="$(pwd)/vendor/tdjson/libtdjson.so.1"
        SMOKE=./tdjson_smoke
    fi
    if [ -z "$VEND" ]; then
        echo "NO VENDORED TDJSON on this host — the live transport is unproven."
        echo "Shopping list (TELEGRAM.md §1): stage the official TDLib JSON library as"
        echo "  vendor/tdjson/libtdjson.so   (Linux; the .1 soname also works) or"
        echo "  vendor/tdjson/tdjson.dll     (Windows, plus its ssl/crypto/z deps)"
        FAIL=1
        ask "Continue to the credential check anyway?" || abort "step 1 failed — stopped before touching anything real"
    else
        if [ "$HOSTKIND" = windows ]; then
            TD_DIR=$(cygpath -u "$(dirname "$VEND")")
            NUMBAT_TDJSON="$VEND" PATH="$TD_DIR:$PATH" "$SMOKE" "$VEND" || FAIL=1
        else
            NUMBAT_TDJSON="$VEND" "$SMOKE" "$VEND" || FAIL=1
        fi
        [ "$FAIL" -eq 0 ] || abort "the tdjson seam failed — stop, do not start the daemon"
        echo "step 1 OK: the real tdjson loads, zero credentials used."
    fi
fi

# ------------------------------------------------ step 2: credentials exist
step "Step 2/6 — verify the credentials EXIST in ~/.env (never printed)"
if [ "$DRY" -eq 1 ]; then
    echo "(dry-run) would grep -c '^NUMBAT_TG_TOKEN=' ~/.env   (and API_ID / API_HASH / CHAT_ID)"
    echo "(dry-run) SUCCESS: TOKEN, API_ID, API_HASH present (+ CHAT_ID for the bind)"
else
    ENVF="$HOME/.env"
    [ "$HOSTKIND" = windows ] && [ ! -f "$ENVF" ] && ENVF="$USERPROFILE/.env"
    MISS=""
    for k in NUMBAT_TG_TOKEN NUMBAT_TG_API_ID NUMBAT_TG_API_HASH; do
        n=$(grep -c "^$k=" "$ENVF" 2>/dev/null || echo 0)
        env_n=$(printenv "$k" | wc -c)
        if [ "$n" -ge 1 ] || [ "$env_n" -gt 1 ]; then
            echo "  $k: present (env or ~/.env)"
        else
            echo "  $k: MISSING"
            MISS="$MISS $k"
        fi
    done
    n=$(grep -c "^NUMBAT_TG_CHAT_ID=" "$ENVF" 2>/dev/null || echo 0)
    if [ "$n" -ge 1 ] || [ "$(printenv NUMBAT_TG_CHAT_ID | wc -c)" -gt 1 ]; then
        echo "  NUMBAT_TG_CHAT_ID: present (the bind command will still name it)"
    else
        echo "  NUMBAT_TG_CHAT_ID: not set yet — you need the chat id for step 4"
        echo "    (DM the bot once, then read the id via @userinfobot; TELEGRAM.md §3)"
    fi
    [ -n "$MISS" ] && FAIL=1 && \
        echo "missing:$MISS — fill ~/.env (or the shell env) before going further." && \
        echo "  ~/.env lines look like: NUMBAT_TG_TOKEN=<value>   (never commit this file)"
    [ "$FAIL" -eq 0 ] || \
        ask "Credentials are incomplete — continue to the printed walkthrough anyway?" \
        || abort "credentials missing — stopped"
fi

# --------------------------------------------- steps 3-6: the printed run
SOCKET_DEFAULT="tg-daemon-state/telegramd.sock"
case "$HOSTKIND" in
    windows)
        RUNHOST="Lappy (the POSIX host — runner.c is fork + /bin/sh, tgdclient is AF_UNIX-only)"
        DAEMON="./numbat-telegramd"; SMOKE_NOTE=""
        KERNEL="./numbat"; SOCKET="$SOCKET_DEFAULT";;
    *)
        RUNHOST="this host"
        DAEMON="./numbat-telegramd"
        KERNEL="./numbat"; SOCKET="$SOCKET_DEFAULT";;
esac

step "Step 3/6 — start numbat-telegramd against the REAL bot (owner runs it)"
if [ "$DRY" -eq 1 ] || ask "Print the daemon start command?"; then
    echo
    echo "  ON $RUNHOST, in another terminal, from the repo root:"
    echo
    echo "    $DAEMON"
    echo
    echo "  Expected (success): 'numbat-telegramd: serving $SOCKET — token file ... — bound chat 0' —"
    echo "  it stays running; Ctrl-C stops it."
    echo "  Failures are loud + fail-closed: exit 2 tdjson/transport · 3 credentials ·"
    echo "  4 ledger · 5 socket — the reason and the exact shopping list print each time."
else
    abort "stopped before the daemon step"
fi

step "Step 4/6 — the console bind act (owner runs it)"
if [ "$DRY" -eq 1 ] || ask "Print the bind command?"; then
    echo
    echo "  While the daemon is NOT running (the bind is a console act: ledger record + exit),"
    echo "  with YOUR chat id and numeric Telegram user id filled in:"
    echo
    echo "    $DAEMON --bind-chat <CHAT_ID> --owner <USER_ID>"
    echo
    echo "  Expected (success): 'numbat-telegramd: chat <CHAT_ID> bound to owner <USER_ID>'"
    echo "  and a chat-bind record in <state-dir>/tg-ledger.jsonl. A chat can NEVER"
    echo "  authorize itself by DMing the bot — the bind is console-only (§3.1)."
else
    abort "stopped before the bind step"
fi

step "Step 5/6 — the kernel escalate command (owner runs it)"
if [ "$DRY" -eq 1 ] || ask "Print the escalate command?"; then
    echo
    echo "  ON $RUNHOST, with the daemon from step 3 running, from the repo root:"
    echo
    echo "    $KERNEL --goal \"escalate: M7 live fire\" --rounds 6 \\"
    echo "            --workspace ws-m7 --telegramd $SOCKET"
    echo
    echo "  The 'escalate:' goal marker drives round 1 into an R2 escalation —"
    echo "  THE REAL TAP TRIGGER. Expected: the bot messages your bound chat with the"
    echo "  command, a DENY-only keyboard (R2: a tap can never approve), and the typed"
    echo "  phrase instruction; the kernel blocks in poll_approval until you act."
    echo "  (numbat_stub works the same way if you want the offline proposer.)"
else
    abort "stopped before the escalate step"
fi

step "Step 6/6 — the tap / typed phrase"
if [ "$DRY" -eq 1 ] || ask "Print the tap instructions?"; then
    cat <<'EOF'

  In YOUR Telegram chat with the bot, the escalation message shows the command,
  its sha256 prefix, and 'Silence = DENY'. Your one owner act decides:

    - R2 (this run): the keyboard is DENY-ONLY. To approve, TYPE the phrase
      the message shows:  approve <hash8>     (exactly that, 8 hex chars;
      case-insensitive on the hex, optional spaces around it)
    - R0/R1 (future runs): tap ✅ APPROVE / ❌ DENY — a tap decides, no typing.
    - Silence until the timeout (default 300 s) auto-DENIES.

  Rejections are fail-closed and ledgered: wrong tapper, wrong chat, expired,
  double-tap, edited message, forwarded message, wrong hash8, R2 tap.

EOF
    echo "WHAT SUCCESS LOOKS LIKE (the ledger chain, in order):"
    echo "  esc-open -> esc-response (typed-confirm for R2 / tap-approve for R0/R1)"
    echo "          -> esc-resolved -> notify-sent -> kernel 'escalate-allowed'"
    echo "  The kernel then RUNS the approved command (curl --version) and finishes;"
    echo "  every leg carries esc_id + command_hash in rounds.jsonl and tg-ledger.jsonl."
    echo
    echo "WHAT FAILURE LOOKS LIKE: kernel prints 'escalate-denied' (+ reason), the"
    echo "  daemon ledgers esc-response rejected-<reason> or silence-expiry; daemon"
    echo "  death mid-poll = EOF = DENY; nothing runs through the owner lane."
    echo
    echo "Reset for another attempt: re-run step 5 (the old esc stays resolved;"
    echo "  duplicate esc_ids open nothing). Stop everything: Ctrl-C the daemon."
else
    abort "stopped before the instructions"
fi

echo
if [ "$FAIL" -eq 0 ]; then
    echo "LIVE-FIRE WALKTHROUGH COMPLETE — the run itself is yours (owner-gated)."
else
    echo "WALKTHROUGH REACHED THE END WITH WARNINGS — fix the FAIL notes above first."
fi
exit "$FAIL"
