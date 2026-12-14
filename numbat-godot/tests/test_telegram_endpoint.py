"""SPEC-35 M5 — pytest coverage for the seam's telegram_report() / GET /telegram.

Pure tests: no network, no server process — they call the exact function the
HTTP handler JSON-encodes, on the committed fixture tests/
telegram_fixture.jsonl. The fixture is a FROZEN SNAPSHOT of a live daemon
ledger (numbat-telegramd, SPEC-37 §3.2 shapes, verified against tgdaemon.c's
record writers), so every clock-dependent assertion passes an INJECTABLE
`now` — determinism by construction, never sleep-and-hope.

  * the shape      -> exactly {path, exists, source, note, now, records_seen,
                      records_skipped, counts, binding, chats, open,
                      responses, refusals, proposals, timeline}
  * the fixture    -> every projection matches a HAND-COUNT of the 23 records
                      (counts, binding, chats, open, responses, refusals,
                      proposals, timeline tags)
  * the law shapes -> open = esc-open minus esc-resolved (a rejection does
                      NOT close one); expiry math is server-side and signed;
                      decisions join from the LAST esc-resolved; unresolved
                      stays None; command TEXT appears nowhere
  * determinism    -> a frozen `now` makes the whole payload byte-stable
  * paths          -> committed default, env NUMBAT_TG_LEDGER, explicit arg
                      (arg wins), ?-style source label fixture vs ledger
  * fail-open      -> missing file, corrupt lines, non-dict lines, unknown
                      kinds, a directory as path — honest payloads, never a
                      raise (the endpoint never 500s)
"""
from __future__ import annotations

import calendar
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "telegram_fixture.jsonl"

T0 = calendar.timegm((2026, 12, 15, 5, 0, 0))   # the fixture's snapshot moment
CHAT = 987654321
OWNER = 424242

SHAPE_KEYS = {"path", "exists", "source", "note", "now", "records_seen",
              "records_skipped", "counts", "binding", "chats", "open",
              "responses", "refusals", "proposals", "timeline"}
OPEN_KEYS = {"esc_id", "chat_id", "hash8", "tier", "opened_ts", "expires_at",
             "expired", "expires_in_s"}
RESPONSE_KEYS = {"ts", "esc_id", "how", "nonce_spent", "decision"}
REFUSAL_KEYS = {"count", "last_reason", "last_ts"}
TIMELINE_KEYS = {"ts", "kind", "tag", "chat_id", "esc_id", "hash8", "tier",
                 "how", "decision", "reason", "proposal_id", "text_hash",
                 "bound_by"}
TAGS = {"APPROVAL REQUEST", "HUMAN COMMAND", "AGENT MESSAGE", "SYSTEM EVENT"}

# The fixture's hand count (23 records) — the truth these tests assert against.
HAND_COUNTS = {"chat-bind": 2, "chat-unbind": 1, "esc-open": 4,
               "esc-response": 5, "esc-resolved": 3, "notify-sent": 3,
               "proposal-in": 2, "digest-sent": 1, "refused": 2}


@pytest.fixture()
def server_module() -> Any:
    """The seam module loaded by explicit path (no sys.path shadow games)."""
    spec = importlib.util.spec_from_file_location(
        "numbat_seam_server_telegram", ROOT / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def clean_env(monkeypatch) -> None:
    monkeypatch.delenv("NUMBAT_TG_LEDGER", raising=False)


def rep_at(mod, now: float = float(T0), **kw) -> dict:
    return mod.telegram_report(now=now, **kw)


# ------------------------------------------------------------------ the shape

def test_fixture_report_carries_the_exact_shape(server_module, clean_env) -> None:
    rep = rep_at(server_module)
    assert set(rep) == SHAPE_KEYS
    assert rep["exists"] is True
    assert rep["source"] == "fixture"
    assert rep["records_seen"] == 23 and rep["records_skipped"] == 0
    assert rep["now"] == float(T0)
    assert rep["path"] == str(FIXTURE)
    assert "Lappy" in rep["note"] and "NUMBAT_TG_LEDGER" in rep["note"]


def test_counts_match_the_hand_count(server_module, clean_env) -> None:
    rep = rep_at(server_module)
    assert {k: v for k, v in rep["counts"].items() if v} == HAND_COUNTS
    assert sum(rep["counts"].values()) == 23


# ---------------------------------------------------------------- the binding

def test_binding_is_replayed_from_the_records(server_module, clean_env) -> None:
    rep = rep_at(server_module)
    b = rep["binding"]
    assert b["state"] == "bound" and b["chat_id"] == CHAT
    assert b["owner_user_id"] == OWNER and b["bound_by"] == "console"


def test_unbound_chat_keeps_its_row(server_module, clean_env) -> None:
    """A bound-then-unbound chat stays listed, as UNBOUND — never erased."""
    rep = rep_at(server_module)
    assert [(c["chat_id"], c["state"]) for c in rep["chats"]] == \
        [(CHAT, "bound"), (555000111, "unbound")]


# ----------------------------------------------------------- open escalations

def test_open_is_esc_open_minus_resolved(server_module, clean_env) -> None:
    """esc1-3 resolved; esc4 has only a rejection — a rejection never closes."""
    rep = rep_at(server_module)
    assert [o["esc_id"] for o in rep["open"]] == [4]
    o = rep["open"][0]
    assert set(o) == OPEN_KEYS
    assert o["hash8"] == "d4e5f6a7" and o["tier"] == "R1"
    assert o["chat_id"] == CHAT
    assert o["expires_at"] == T0 + 240 and o["opened_ts"] == T0 - 150


def test_expiry_math_is_server_side_and_signed(server_module, clean_env) -> None:
    rep = rep_at(server_module, now=float(T0))          # 240s before expiry
    assert rep["open"][0]["expired"] is False
    assert rep["open"][0]["expires_in_s"] == 240
    rep = rep_at(server_module, now=float(T0 + 241))    # past it
    assert rep["open"][0]["expired"] is True
    assert rep["open"][0]["expires_in_s"] == -1
    rep = rep_at(server_module, now=float(T0 + 10_000))
    assert rep["open"][0]["expired"] is True


def test_command_text_never_appears_anywhere(server_module, clean_env) -> None:
    """SPEC-37 §3.2: the daemon's ledger carries hashes + ids, no command text.

    The fixture has no command-text field at all, so the strongest honest
    assertion is: no projected RECORD value is a long free-text string (the
    provenance fields path/note are prose by design and are excluded).
    """
    rep = rep_at(server_module)
    longest = ""

    def walk(v) -> None:
        nonlocal longest
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and len(v) > len(longest):
            longest = v

    for section in ("counts", "binding", "chats", "open", "responses",
                    "refusals", "proposals", "timeline"):
        walk(rep[section])
    assert len(longest) <= 64           # hashes/ids/kinds — never a command


# ------------------------------------------------------------------ responses

def test_responses_join_the_escalations_last_decision(server_module, clean_env) -> None:
    rep = rep_at(server_module)
    assert all(set(r) == RESPONSE_KEYS for r in rep["responses"])
    got = [(r["esc_id"], r["how"], r["decision"]) for r in rep["responses"]]
    assert got == [
        (1, "tap-approve", "approved"),
        (2, "silence-expiry", "expired"),
        (3, "rejected-r2-tap", "approved"),   # esc3's final verdict (typed-confirm)
        (3, "typed-confirm", "approved"),
        (4, "rejected-wrong-tapper", None),   # unresolved — honestly None
    ]


def test_nonce_spent_tells_rejections_from_resolutions(server_module, clean_env) -> None:
    """A rejection burns nothing (nonce_used "") — still DENY (SPEC-37 §3.2)."""
    rep = rep_at(server_module)
    spent = {(r["esc_id"], r["how"]): r["nonce_spent"] for r in rep["responses"]}
    assert spent[(3, "rejected-r2-tap")] is False
    assert spent[(4, "rejected-wrong-tapper")] is False
    assert spent[(1, "tap-approve")] is True
    assert spent[(3, "typed-confirm")] is True


def test_r2_tap_rejection_is_present_in_the_story(server_module, clean_env) -> None:
    """The R2 typed-confirm law shows up in the record stream (SPEC-37 §3.3)."""
    rep = rep_at(server_module)
    hows = [r["how"] for r in rep["responses"]]
    assert "rejected-r2-tap" in hows and "typed-confirm" in hows


# ------------------------------------------------------- refusals + proposals

def test_refusals_count_and_last_reason(server_module, clean_env) -> None:
    rep = rep_at(server_module)
    assert set(rep["refusals"]) == REFUSAL_KEYS
    assert rep["refusals"]["count"] == 2
    assert rep["refusals"]["last_reason"] == "rate-limited"
    assert rep["refusals"]["last_ts"] == T0 - 40


def test_proposals_carry_hashes_only(server_module, clean_env) -> None:
    rep = rep_at(server_module)
    assert rep["proposals"]["count"] == 2
    last = rep["proposals"]["last"]
    assert last["proposal_id"] == 2 and last["chat_id"] == CHAT
    assert len(last["text_hash"]) == 64
    int(last["text_hash"], 16)              # hex


def test_timeline_tags_are_words_from_the_vision_taxonomy(server_module, clean_env) -> None:
    """Every timeline line is tagged in WORDS (VISION-8 §3C; BIBLE 17)."""
    rep = rep_at(server_module)
    assert len(rep["timeline"]) == 23
    tags = {t["tag"] for t in rep["timeline"]}
    assert tags <= TAGS
    assert {"APPROVAL REQUEST", "HUMAN COMMAND", "AGENT MESSAGE",
            "SYSTEM EVENT"} <= tags          # all four really occur
    for t in rep["timeline"]:
        assert set(t) <= TIMELINE_KEYS
    kinds_to_tags = {t["kind"]: t["tag"] for t in rep["timeline"]}
    assert kinds_to_tags["esc-open"] == "APPROVAL REQUEST"
    assert kinds_to_tags["esc-response"] == "HUMAN COMMAND"
    assert kinds_to_tags["notify-sent"] == "AGENT MESSAGE"
    assert kinds_to_tags["refused"] == "SYSTEM EVENT"
    # timeline stays in ledger order (the view renders newest-first)
    ts_list = [t["ts"] for t in rep["timeline"]]
    assert ts_list == sorted(ts_list)


# --------------------------------------------------------------- determinism

def test_frozen_now_makes_the_payload_byte_stable(server_module, clean_env) -> None:
    a = rep_at(server_module)
    b = rep_at(server_module)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_now_is_the_one_live_ticking_field(server_module, clean_env) -> None:
    """Two calls at real wall clock may differ ONLY where now matters."""
    live_a = server_module.telegram_report()
    live_b = server_module.telegram_report()
    live_b["now"] = live_a["now"]           # normalise the clock
    if live_a["open"]:
        for o in live_a["open"]:
            o["expires_in_s"] = None
        for o in live_b["open"]:
            o["expires_in_s"] = None
        assert [o["expired"] for o in live_a["open"]] \
            == [o["expired"] for o in live_b["open"]]
    assert json.dumps(live_a, sort_keys=True) == json.dumps(live_b, sort_keys=True)


# ---------------------------------------------------------------- fixture hash

def test_fixture_lines_carry_the_daemons_self_hash(server_module, clean_env) -> None:
    """Every fixture line verifies under ledger.c's law: sha256 over the line
    with record_hash empty — the fixture is the daemon's shape, not a mimic."""
    for ln in FIXTURE.read_text(encoding="utf-8").splitlines():
        rec = json.loads(ln)
        hashable = json.dumps(rec, separators=(",", ":")).replace(
            '"record_hash":"%s"' % rec["record_hash"], '"record_hash":""')
        assert hashlib.sha256(hashable.encode("utf-8")).hexdigest() \
            == rec["record_hash"]


# ----------------------------------------------------------------- the paths

def test_default_path_is_the_committed_fixture(server_module, clean_env) -> None:
    rep = rep_at(server_module)
    assert rep["path"] == str(server_module.TG_LEDGER_DEFAULT)
    assert rep["source"] == "fixture"


def test_env_ledger_path_override(server_module, tmp_path, monkeypatch) -> None:
    void = tmp_path / "void.jsonl"
    monkeypatch.setenv("NUMBAT_TG_LEDGER", str(void))
    rep = rep_at(server_module)
    assert rep["path"] == str(void)
    assert rep["exists"] is False
    assert rep["source"] == "ledger"        # an env path is a live claim
    assert rep["records_seen"] == 0 and rep["open"] == [] and rep["chats"] == []
    assert rep["binding"] == {"state": "none"}
    assert "no telegram ledger yet" in rep["note"]


def test_explicit_path_wins_over_env(server_module, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("NUMBAT_TG_LEDGER", str(tmp_path / "env.jsonl"))
    rep = rep_at(server_module, path=str(FIXTURE))
    assert rep["path"] == str(FIXTURE)
    assert rep["records_seen"] == 23


def test_a_real_ledger_path_is_labeled_ledger(server_module, tmp_path, clean_env) -> None:
    other = tmp_path / "tg-ledger.jsonl"
    other.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    rep = rep_at(server_module, path=str(other))
    assert rep["source"] == "ledger"
    assert rep["records_seen"] == 23
    assert rep["note"] == ""                # nothing wrong to say


# ------------------------------------------------------------------ fail-open

def test_missing_file_is_the_honest_empty_state(server_module, tmp_path, clean_env) -> None:
    rep = rep_at(server_module, path=str(tmp_path / "nope.jsonl"))
    assert "error" not in rep
    assert rep["exists"] is False and rep["records_seen"] == 0
    assert rep["open"] == [] and rep["responses"] == [] and rep["chats"] == []
    assert rep["refusals"] == {"count": 0, "last_reason": None, "last_ts": None}
    assert rep["proposals"] == {"count": 0, "last": None}
    assert rep["timeline"] == []


def test_corrupt_lines_are_skipped_not_fatal(server_module, tmp_path, clean_env) -> None:
    bad = tmp_path / "tg-ledger.jsonl"
    good_lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    bad.write_text("\n".join(["{not json at all", "", good_lines[0],
                              "[1,2,3]", '"a bare string"',
                              good_lines[-1], ""]) + "\n", encoding="utf-8")
    rep = rep_at(server_module, path=str(bad))
    assert "error" not in rep
    assert rep["records_seen"] == 2         # only the two good records
    assert rep["records_skipped"] == 3      # corrupt line + list + bare string
    assert rep["binding"]["state"] == "bound"


def test_unknown_kinds_are_counted_not_projected(server_module, tmp_path, clean_env) -> None:
    """A forward daemon kind must not crash or vanish silently."""
    fwd = tmp_path / "tg-ledger.jsonl"
    fwd.write_text(json.dumps({"kind": "mood", "ts": T0, "value": 7}) + "\n"
                   + FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    rep = rep_at(server_module, path=str(fwd))
    assert rep["records_seen"] == 23
    assert rep["records_skipped"] == 1
    assert "mood" not in rep["counts"]
    assert all(t["kind"] != "mood" for t in rep["timeline"])


def test_a_directory_as_path_never_raises(server_module, tmp_path, clean_env) -> None:
    rep = rep_at(server_module, path=str(tmp_path))
    assert "error" not in rep
    assert rep["records_seen"] == 0 and rep["exists"] is True


def test_garbage_field_types_are_tolerated(server_module, tmp_path, clean_env) -> None:
    """Wrong-typed fields degrade to None, never raise, never invent."""
    f = tmp_path / "tg-ledger.jsonl"
    rows = [
        {"kind": "chat-bind", "ts": "not-a-number", "chat_id": "x",
         "owner_user_id": None, "bound_at": [], "bound_by": 5},
        {"kind": "esc-open", "ts": T0, "esc_id": "nine", "chat_id": CHAT,
         "hash8": 12345, "tier": False, "expires_at": None},
        {"kind": "refused", "ts": T0, "reason": ""},
    ]
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    rep = rep_at(server_module, path=str(f))
    assert "error" not in rep
    # a bind whose chat_id is unparseable binds NOTHING — honestly no chat
    assert rep["binding"] == {"state": "none"} and rep["chats"] == []
    assert rep["open"] == []                # esc_id "nine" is not an id
    assert rep["refusals"]["count"] == 1 and rep["refusals"]["last_reason"] is None


def test_empty_file_is_an_empty_feed(server_module, tmp_path, clean_env) -> None:
    f = tmp_path / "tg-ledger.jsonl"
    f.write_text("\n\n", encoding="utf-8")
    rep = rep_at(server_module, path=str(f))
    assert "error" not in rep
    assert rep["exists"] is True and rep["records_seen"] == 0
    assert rep["binding"] == {"state": "none"}
