#!/usr/bin/env bash
# build_windows.sh — the Windows/MinGW leg of the numbat-os build matrix.
#
# Builds the telegramd daemon leg + the offline suites with Rog's
# MinGW-Builds gcc and runs them OFFLINE (fake tdjson, real local sockets,
# injected clock, no network). Run it from Git Bash on Windows:
#
#     bash build_windows.sh          # build + run every offline suite
#     bash build_windows.sh --build-only
#
# json-c comes from the pinned vendored build (vendor/build_jsonc.sh —
# json-c 0.19, tag json-c-0.19-20260627, sha256-checked on fetch).
#
# THE HONEST MATRIX (what cannot build on Windows and why):
#   - numbat / numbat_stub (the kernel): runner.c is fork + /bin/sh by
#     construction — POSIX-only, reported not fixed (owner decision);
#     d1decider.c and main.c additionally need libcurl, which the MinGW
#     toolchain does not ship. main.c's mkdir(2) is the POSIX two-arg form.
#   - the spawn gates inside test_telegramd / test_tgdclient (exit-2 /
#     exit-3 child-process checks) SKIP honestly here: they need POSIX
#     process spawning. Everything else runs for real.
set -u
cd "$(dirname "$0")"
FAIL=0
BUILD_ONLY=0
[ "${1:-}" = "--build-only" ] && BUILD_ONLY=1

case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) ;;
    *) echo "build_windows.sh: this is the WINDOWS leg — on Linux run ./selftest.sh"; exit 2;;
esac

# --- 1. the pinned vendored json-c (idempotent; sha256-checked) ---
bash vendor/build_jsonc.sh || FAIL=1
JSONC_INC="-Ivendor/jsonc/include"
JSONC_LIB="-Lvendor/jsonc/lib -ljson-c"
WIN_LIBS="-lws2_32"

# --- 2. build everything that ports ---
# always rebuild — a stale binary must never grade itself
rm -f selftest.exe test_telegram.exe numbat-telegramd.exe telegramd_stub.exe \
      test_telegramd.exe test_tgdclient.exe tdjson_smoke.exe test_c_vectors.exe

echo "== build: kernel unit leg (sha256 / gate / ledger) =="
gcc -O2 -Wall -DNUMBAT_SELFTEST_MAIN -o selftest.exe \
    sha256.c gate.c ledger.c selftest.c || FAIL=1

echo "== build: telegram organ unit leg =="
gcc -O2 -Wall -DNUMBAT_TELEGRAM_TEST $JSONC_INC -o test_telegram.exe \
    telegram.c test_telegram.c $JSONC_LIB $WIN_LIBS || FAIL=1

echo "== build: numbat-telegramd (real daemon binary) =="
gcc -O2 -Wall $JSONC_INC -o numbat-telegramd.exe \
    tg_ops_dl.c tgsock.c tgproto.c tgdaemon.c main_telegramd.c \
    sha256.c ledger.c $JSONC_LIB $WIN_LIBS || FAIL=1

echo "== build: telegramd_stub (fake tdjson daemon) =="
gcc -O2 -Wall -DNUMBAT_STUB_TDJSON $JSONC_INC -o telegramd_stub.exe \
    tg_ops_dl.c tgsock.c tgproto.c fake_tdjson.c tgdaemon.c main_telegramd.c \
    sha256.c ledger.c $JSONC_LIB $WIN_LIBS || FAIL=1

echo "== build: daemon suite =="
gcc -O2 -Wall -DNUMBAT_TELEGRAMD_TEST $JSONC_INC -o test_telegramd.exe \
    tg_ops_dl.c tgsock.c tgproto.c fake_tdjson.c tgdaemon.c test_telegramd.c \
    sha256.c ledger.c $JSONC_LIB $WIN_LIBS || FAIL=1

echo "== build: kernel telegramd-client suite =="
gcc -O2 -Wall -DNUMBAT_TGDCLIENT_TEST $JSONC_INC -o test_tgdclient.exe \
    tgdclient.c tgsock.c test_tgdclient.c sha256.c $JSONC_LIB $WIN_LIBS || FAIL=1

echo "== build: tdjson load smoke (owner gate 1, credential-free) =="
gcc -O2 -Wall -o tdjson_smoke.exe tg_ops_dl.c tdjson_smoke.c || FAIL=1

echo "== build: kernel c-vectors verifier (SPEC-38 M5, C client vs the Python-sealed oracle) =="
gcc -O2 -Wall -o test_c_vectors.exe test_c_vectors.c sha256.c tgsock.c \
    $JSONC_INC $JSONC_LIB $WIN_LIBS || FAIL=1

if [ "$FAIL" -ne 0 ]; then echo "BUILD FAILED"; exit 1; fi
[ "$BUILD_ONLY" -eq 1 ] && { echo "BUILD OK (--build-only, suites not run)"; exit 0; }

# --- 3. run the offline suites ---
echo "== run: unit selftest =="
./selftest.exe || FAIL=1

echo "== run: telegram organ checks =="
./test_telegram.exe || FAIL=1

echo "== run: telegramd daemon checks (SPEC-37 M0-M6, fake tdjson) =="
./test_telegramd.exe || FAIL=1

echo "== run: kernel telegramd-client checks (SPEC-37 M5) =="
./test_tgdclient.exe || FAIL=1

echo "== run: tdjson load smoke (credential-free, real vendored DLL) =="
if [ -f vendor/tdjson/tdjson.dll ]; then
    TD_VEND=$(cygpath -m "$(pwd)")/vendor/tdjson/tdjson.dll
    TD_DIR=$(cygpath -u "$(pwd)/vendor/tdjson")
    NUMBAT_TDJSON="$TD_VEND" PATH="$TD_DIR:$PATH" \
        ./tdjson_smoke.exe "$TD_VEND" || FAIL=1
else
    echo "SKIP: no vendored tdjson — the live-load smoke stays owner-gated"
fi

echo "== run: kernel c-vectors checks (SPEC-38 M5, C client leg) =="
# The staged fixture is a byte-identical copy of qa/numbat-protocol/
# c-vectors.jsonl — the Python-sealed oracle, single source of truth, never
# regenerated from C — and is cmp-checked against it when the oracle tree is
# beside this one, so the fixture cannot rot silently.
if [ ! -f fixtures/c-vectors.jsonl ]; then
    echo "SKIP: fixtures/c-vectors.jsonl absent — the Python-sealed oracle is not staged; the C M5 leg did NOT run"
elif [ ! -x ./test_c_vectors.exe ]; then
    echo "SKIP: test_c_vectors.exe did not build — the C M5 leg did NOT run"
    FAIL=1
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
    ./test_c_vectors.exe fixtures/c-vectors.jsonl || FAIL=1
fi

echo "== the honest Windows matrix =="
echo "BUILT + RUN: selftest, test_telegram, test_telegramd, test_tgdclient,"
echo "             numbat-telegramd, telegramd_stub, tdjson_smoke,"
echo "             test_c_vectors (SPEC-38 M5: C client vs the Python-sealed"
echo "             c-vectors oracle — canonical bytes, hash, signature, wire"
echo "             round-trip; loopback sockets, offline)"
echo "NOT BUILT:   numbat, numbat_stub (kernel) — runner.c is fork + /bin/sh"
echo "             (POSIX-only by owner decision), d1decider.c + main.c need"
echo "             libcurl (absent from MinGW), main.c mkdir(2) is POSIX"
echo "SKIPPED:     the exit-2/exit-3 spawn gates (POSIX process spawning)"

if [ "$FAIL" -eq 0 ]; then
    echo "WINDOWS SELFTEST OK"
else
    echo "WINDOWS SELFTEST FAILED"
fi
exit "$FAIL"
