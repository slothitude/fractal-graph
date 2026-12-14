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
rm -f ./selftest ./numbat_stub ./test_telegram
gcc -O2 -Wall -DNUMBAT_SELFTEST_MAIN -o selftest \
    sha256.c gate.c ledger.c selftest.c || FAIL=1
gcc -O2 -Wall -DNUMBAT_TELEGRAM_TEST -o test_telegram \
    telegram.c test_telegram.c -ljson-c -ldl || FAIL=1
gcc -O2 -Wall -DNUMBAT_STUB_DECIDER -o numbat_stub \
    sha256.c gate.c ledger.c d1decider.c runner.c proposer.c main.c \
    telegram.c -lcurl -ljson-c -ldl || FAIL=1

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

if [ "$FAIL" -eq 0 ]; then
    echo "SELFTEST OK"
else
    echo "SELFTEST FAILED"
fi
exit "$FAIL"
