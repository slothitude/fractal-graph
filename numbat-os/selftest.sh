#!/usr/bin/env bash
# selftest.sh — pure offline checks for the Numbat OS kernel.
# 1. ./selftest        sha256 vectors, gate denylist/shape/classify/policy,
#                      ledger append + self-hash presence
# 2. ./test_telegram   telegram organ: pure JSON payload builders + honest
#                      SKIP (and fail-closed check) when tdjson/env are absent
# 3. ./numbat_stub     full offline loop test (stub decider + stub proposer,
#                      no network): propose -> classify -> decide -> policy ->
#                      run -> ledger -> verified finish
# Builds each binary first if it is missing.
set -u
cd "$(dirname "$0")"
FAIL=0

# always rebuild — a stale binary must never grade itself
rm -f ./selftest ./numbat_stub ./test_telegram ./test_c_vectors
gcc -O2 -Wall -DNUMBAT_SELFTEST_MAIN -o selftest \
    sha256.c gate.c ledger.c selftest.c || FAIL=1
gcc -O2 -Wall -DNUMBAT_TELEGRAM_TEST -o test_telegram \
    telegram.c test_telegram.c -ljson-c -ldl || FAIL=1
gcc -O2 -Wall -DNUMBAT_STUB_DECIDER -o numbat_stub \
    sha256.c gate.c ledger.c d1decider.c runner.c proposer.c main.c \
    telegram.c tgdclient.c tgsock.c -lcurl -ljson-c -ldl || FAIL=1

echo "== unit selftest =="
./selftest || FAIL=1

echo "== telegram organ checks =="
./test_telegram || FAIL=1

echo "== offline loop test (stubbed decider) =="
WS=/tmp/numbat-ws
rm -rf "$WS"
OUT=$(./numbat_stub --goal "create a file named stub_note.txt containing hello-numbat, then read it back" \
        --workspace "$WS" --rounds 6)
RC=$?
echo "$OUT"
echo "$OUT" | grep -q '"finished": true' || { echo "FAIL: loop did not finish"; FAIL=1; }
echo "$OUT" | grep -q '"stopped_reason": "finish-verified"' || { echo "FAIL: finish not verified"; FAIL=1; }
echo "$OUT" | grep -q '"allow"' || { echo "FAIL: no allow round"; FAIL=1; }
[ "$RC" -eq 0 ] || { echo "FAIL: numbat_stub exited $RC"; FAIL=1; }
[ -f "$WS/stub_note.txt" ] || { echo "FAIL: stub workspace file missing"; FAIL=1; }
grep -q "hello-numbat" "$WS/stub_note.txt" 2>/dev/null || { echo "FAIL: stub file content wrong"; FAIL=1; }
[ -f "$WS/rounds.jsonl" ] || { echo "FAIL: rounds.jsonl missing"; FAIL=1; }
grep -Eq '"record_hash":"[0-9a-f]{64}' "$WS/rounds.jsonl" || { echo "FAIL: ledger missing filled record_hash"; FAIL=1; }
LINES=$(wc -l < "$WS/rounds.jsonl")
[ "$LINES" -eq 4 ] || { echo "FAIL: expected 4 ledger lines (echo, cat, finish-reject, finish-accept), got $LINES"; FAIL=1; }
grep -q '"decision":"refused"' "$WS/rounds.jsonl" && { echo "FAIL: unexpected refusal in stub run"; FAIL=1; }

# --- SPEC-37 numbat-telegramd (M0-M3): offline daemon suite ---
# Fake tdjson + real local sockets + injected clock; the real daemon binary
# and its stub build are also built so test_telegramd can spawn them for
# the exit-2 / exit-3 gates (POSIX).
rm -f ./numbat-telegramd ./test_telegramd ./telegramd_stub
TG_LIBS="-ljson-c -ldl"
TG_TEST_LIBS="-ljson-c"
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) TG_LIBS="-ljson-c -lws2_32"; TG_TEST_LIBS="-ljson-c -lws2_32";;
esac
gcc -O2 -Wall -o numbat-telegramd \
    tg_ops_dl.c tgsock.c tgproto.c tgdaemon.c main_telegramd.c \
    sha256.c ledger.c $TG_LIBS || FAIL=1
gcc -O2 -Wall -DNUMBAT_STUB_TDJSON -o telegramd_stub \
    tg_ops_dl.c tgsock.c tgproto.c fake_tdjson.c tgdaemon.c main_telegramd.c \
    sha256.c ledger.c $TG_LIBS || FAIL=1
gcc -O2 -Wall -DNUMBAT_TELEGRAMD_TEST -o test_telegramd \
    tg_ops_dl.c tgsock.c tgproto.c fake_tdjson.c tgdaemon.c test_telegramd.c \
    sha256.c ledger.c $TG_LIBS || FAIL=1

echo "== telegramd daemon checks (SPEC-37 M0-M6) =="
[ -x ./test_telegramd ] && ./test_telegramd || FAIL=1

# --- SPEC-37 M5: the kernel-side thin client gate (needs json-c; the
# spawn gates need POSIX — they SKIP honestly where unavailable) ---
rm -f ./test_tgdclient
gcc -O2 -Wall -DNUMBAT_TGDCLIENT_TEST -o test_tgdclient \
    tgdclient.c tgsock.c test_tgdclient.c sha256.c $TG_TEST_LIBS || FAIL=1
echo "== kernel telegramd-client checks (SPEC-37 M5) =="
[ -x ./test_tgdclient ] && ./test_tgdclient || FAIL=1

# --- SPEC-38 M5: the C-CLIENT leg — the kernel independently reproduces the
# Python-sealed envelopes in qa/numbat-protocol/c-vectors.jsonl (byte-identical
# canonical JSON, recomputed sha256 envelope_hash + signature), rejects a
# one-byte tamper and a wrong-family key, and round-trips the sealed envelope
# over loopback HTTP POST /v1/messages to a stub receiver that re-verifies.
# The staged fixture fixtures/c-vectors.jsonl is a byte-identical copy of the
# oracle — the single source of truth, Python-sealed, NEVER regenerated from
# C — and is cmp-checked against it here so it cannot rot silently.
rm -f ./test_c_vectors
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
        CVEC_INC="-Ivendor/jsonc/include"
        CVEC_LIB="-Lvendor/jsonc/lib -ljson-c -lws2_32 -lm";;
    *) CVEC_INC=""; CVEC_LIB="-ljson-c -lm -ldl";;
esac
gcc -O2 -Wall -o test_c_vectors test_c_vectors.c sha256.c tgsock.c \
    $CVEC_INC $CVEC_LIB || FAIL=1
echo "== kernel c-vectors checks (SPEC-38 M5: C client vs the Python-sealed oracle) =="
if [ ! -x ./test_c_vectors ]; then
    echo "SKIP: test_c_vectors did not build — the C M5 leg did NOT run"
    FAIL=1
elif [ ! -f fixtures/c-vectors.jsonl ]; then
    echo "SKIP: fixtures/c-vectors.jsonl absent — the Python-sealed oracle is not staged; the C M5 leg did NOT run"
else
    if [ -f ../numbat-protocol/c-vectors.jsonl ]; then
        if cmp -s fixtures/c-vectors.jsonl ../numbat-protocol/c-vectors.jsonl; then
            echo "PASS  c-vectors fixture is byte-identical to the oracle qa/numbat-protocol/c-vectors.jsonl"
        else
            echo "FAIL: fixtures/c-vectors.jsonl drifted from qa/numbat-protocol/c-vectors.jsonl — re-copy the oracle; never regenerate it from C"
            FAIL=1
        fi
    else
        echo "NOTE: qa/numbat-protocol/c-vectors.jsonl is not beside this tree — the oracle drift check is skipped (the staged fixture is still graded)"
    fi
    ./test_c_vectors fixtures/c-vectors.jsonl || FAIL=1
fi

# --- SPEC-37 owner gate 1 evidence: the credential-free tdjson load smoke.
# Builds everywhere (tg_ops_dl.c needs no json-c); RUNS only when a real
# tdjson is vendored beside it — otherwise an honest SKIP (the live path
# stays owner-gated).
rm -f ./tdjson_smoke
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) SMOKE_LIBS="";;
    *) SMOKE_LIBS="-ldl";;
esac
gcc -O2 -Wall -o tdjson_smoke tg_ops_dl.c tdjson_smoke.c $SMOKE_LIBS || FAIL=1
echo "== tdjson load smoke (SPEC-37 owner gate 1, credential-free) =="
if [ -x ./tdjson_smoke ]; then
    TD_VEND=""
    [ -f vendor/tdjson/tdjson.dll ] && TD_VEND="$(pwd)/vendor/tdjson/tdjson.dll"
    [ -f vendor/tdjson/libtdjson.so ] && TD_VEND="$(pwd)/vendor/tdjson/libtdjson.so"
    if [ -n "$TD_VEND" ]; then
        case "$(uname -s)" in
            MINGW*|MSYS*|CYGWIN*)
                # a drive-letter PATH entry ("C:/...") is mangled by the MSYS
                # pathlist conversion — pass the POSIX form (/c/...) so the
                # child's DLL search really sees the vendor dir
                TD_DIR=$(cygpath -u "$(dirname "$TD_VEND")" 2>/dev/null \
                         || dirname "$TD_VEND")
                NUMBAT_TDJSON="$TD_VEND" PATH="$TD_DIR:$PATH" \
                    ./tdjson_smoke "$TD_VEND" 2>/dev/null || FAIL=1;;
            *)
                NUMBAT_TDJSON="$TD_VEND" ./tdjson_smoke "$TD_VEND" 2>/dev/null || FAIL=1;;
        esac
    else
        echo "SKIP: no vendored tdjson — the live-load smoke stays owner-gated"
    fi
fi

if [ "$FAIL" -eq 0 ]; then
    echo "SELFTEST OK"
else
    echo "SELFTEST FAILED"
fi
exit "$FAIL"
