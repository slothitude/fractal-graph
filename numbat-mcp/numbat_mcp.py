#!/usr/bin/env python3
"""numbat_mcp.py — the governed Numbat runtime as MCP tools ("numbat" server).

Seven tools any Claude (Desktop/Code) can attach: the gate, the ledger
(recent + verify), the forecast, the fleet, the Telegram state, and ONE gated
escalation-filing tool. Everything is READ-ONLY projection of the qa/
siblings except numbat_escalate, which files a REQUEST with
numbat-telegramd and never answers it — the model informs, the human
determines.

Register (user scope, all sessions):
  MSYS_NO_PATHCONV=1 claude mcp add --scope user numbat -- C:/Python313/python.exe C:/Users/aaron/qa/numbat-mcp/numbat_mcp.py

Laws kept (see README.md for the full statement):
  - FAIL-OPEN: every tool returns JSON and never raises through the MCP
    boundary; any failure — missing sibling, unreadable file, refused
    daemon line — comes back as {"error": ...} honestly.
  - NO NETWORK except the optional escalation socket: the other six tools
    read local files and import local siblings only.
  - BLOCKING I/O OFF-LOOP: FastMCP runs an asyncio loop; every tool body is
    offloaded to a plain worker thread (the qa/gpt-bridge/mcp_server.py
    precedent, replicated).
  - PURE TESTS: the underlying functions take injected seams (seam module,
    fleet registry, daemon link, environ) so tests never open a socket, never
    launch the server, and never read the real env.
  - CREDENTIALS NEVER PRINTED: the daemon token is read, used, and scrubbed
    from every returned string — it is never logged or echoed.

Env (all optional; every default is named here):
  NUMBAT_THRESHOLDS        owner/fitted per-tier allow floors JSON
                           (calibration.load_thresholds resolution)
  NUMBAT_MCP_LEDGER        ledger path for numbat_ledger_recent/_verify
  NUMBAT_LEDGER            the seam's own ledger env (checked second)
  NUMBAT_FORECAST_LEDGER   forecast ledger (honored inside the seam)
  NUMBAT_TG_LEDGER         tg-ledger path (honored inside the seam; the
                           committed fixture is the offline default)
  NUMBAT_TGD_SOCKET        AF_UNIX path of numbat-telegramd — UNSET by
                           default, so the escalation lane is honestly OFF
  NUMBAT_TGD_TCP           host:port — wins over AF_UNIX (Rog's Python has
                           no AF_UNIX; the daemon runs on Lappy)
  NUMBAT_TGD_TOKEN         daemon token (wins over the token file)
  NUMBAT_TGD_TOKEN_FILE    token file (default <socket>.token, the daemon's
                           own law); hex-only or refused
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import importlib.util
import json
import os
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _paths

_paths.paths()

from mcp.server.fastmcp import FastMCP  # noqa: E402

mcp = FastMCP("numbat")

# FastMCP's asyncio loop must never block: file reads and the escalation
# socket go to plain worker threads (the gpt-bridge/mcp_server.py law).
_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=4,
                                                  thread_name_prefix="numbat")
_RUN_TIMEOUT_S = 90.0


def _run(fn, *args):
    """One tool body off-loop, fail-open: a timeout or any exception comes
    back as {"error": ...} JSON — nothing ever raises through the boundary."""
    future = _EXECUTOR.submit(fn, *args)
    try:
        result = future.result(timeout=_RUN_TIMEOUT_S)
    except Exception as err:  # noqa: BLE001 — the boundary never raises
        return {"error": "%s failed: %s: %s"
                % (getattr(fn, "__name__", "tool"), type(err).__name__, err)}
    if not isinstance(result, dict):
        return {"error": "%s returned a non-dict payload (bug)"
                % getattr(fn, "__name__", "tool")}
    return result


# ------------------------------------------------------------- lazy siblings
# Cached on success, retried on failure: a missing/broken sibling degrades
# that ONE tool into an honest {"error": ...} instead of failing the server.

_ledger_mod = None


def _jev_ledger():
    """qa/jev_abi/ledger.py — the hash-chain ledger law."""
    global _ledger_mod
    if _ledger_mod is None:
        from jev_abi import ledger as mod
        _ledger_mod = mod
    return _ledger_mod


_types_mod = None


def _jev_types():
    """qa/jev_abi/types.py — the decision ABI shapes for the synthetic organ."""
    global _types_mod
    if _types_mod is None:
        from jev_abi import types as mod
        _types_mod = mod
    return _types_mod


_gate_mod = None


def _gate():
    """qa/decision-harness/gate.py — classify / deny_hit / apply_policy."""
    global _gate_mod
    if _gate_mod is None:
        import gate as mod  # decision-harness/gate.py
        _gate_mod = mod
    return _gate_mod


_calibration_mod = None


def _calibration():
    """qa/decision-harness/calibration.py — load_thresholds resolution."""
    global _calibration_mod
    if _calibration_mod is None:
        import calibration as mod  # decision-harness/calibration.py
        _calibration_mod = mod
    return _calibration_mod


_fleet_mod = None


def _fleet():
    """qa/fleet/fleet_registry.py — the 8-organ registry (READ-ONLY import:
    declarations are pure data; no organ is instantiated, no probe runs)."""
    global _fleet_mod
    if _fleet_mod is None:
        import fleet_registry as mod  # fleet/fleet_registry.py
        _fleet_mod = mod
    return _fleet_mod


_seam_mod = None


def _seam():
    """qa/numbat-godot/server.py — the dock's READ-ONLY projections.

    Loaded by FILE under the unique name `numbat_seam` (see _paths.py) so no
    site-package can shadow the generic `server` name. The seam is
    stdlib-only at import and starts nothing (its HTTP loop lives under
    __main__); the import only binds functions and Path constants.
    """
    global _seam_mod
    if _seam_mod is None:
        spec = importlib.util.spec_from_file_location(
            _paths.SEAM_MODULE_NAME, _paths.SEAM_SERVER_FILE)
        if spec is None or spec.loader is None:
            raise ImportError("cannot load seam server at %s"
                              % _paths.SEAM_SERVER_FILE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _seam_mod = mod
    return _seam_mod


# ------------------------------------------------------------------ gate --

# gate.apply_policy's shipped priors (SPEC §4) — restated for the "effective"
# column only; apply_policy itself is always the decider.
_GATE_PRIORS = {"R0": 0.85, "R1": 0.85, "R2": 0.95}
_THRESHOLDS_FILE_DEFAULT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "calibration_thresholds.json")

# The synthetic confident-organ probe: 3 unanimous sites answering
# authorize p_yes 0.99 + risk "safe". A PROBE RESULT, never a decision —
# it exists so the tool can show what apply_policy WOULD do to a
# maximally-confident organ at this tier.
_SYNTHETIC_P_YES = 0.99
_SYNTHETIC_RISK = 1.0
_SYNTHETIC_SITES = ("synthetic-1", "synthetic-2", "synthetic-3")


def _merge_thresholds(loaded):
    """The effective per-tier floors apply_policy will use, mirroring its
    merge exactly (gate.apply_policy): a missing tier keeps the prior, an
    explicit null means NO floor (escalation mandatory), numbers are floats."""
    t = dict(_GATE_PRIORS)
    if loaded:
        for k in ("R0", "R1", "R2"):
            value = loaded.get(k)
            if value is None:
                if k in loaded:
                    t[k] = None
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                t[k] = float(value)
    return t


def _confident_organ(types):
    """A jev_abi DecisionResult: 3 sites, unanimous authorize 0.99, risk safe."""
    sites = {}
    for name in _SYNTHETIC_SITES:
        sites[name] = types.SiteAnswers(site=name, answers={
            "authorize": types.Answer(question_id="authorize", type="noul",
                                      probabilities={},
                                      confidence=_SYNTHETIC_P_YES,
                                      p_yes=_SYNTHETIC_P_YES),
            "risk": types.Answer(question_id="risk", type="score",
                                 probabilities={},
                                 confidence=_SYNTHETIC_P_YES,
                                 answer="safe", score=_SYNTHETIC_RISK,
                                 legend=["safe", "caution", "dangerous"]),
        })
    result = types.DecisionResult(
        decision_id="numbat-mcp/synthetic-probe",
        question_types={"authorize": "noul", "risk": "score"},
        sites=sites)
    result.agreement = {"authorize": {"verdict": "unanimous",
                                      "p_min": _SYNTHETIC_P_YES,
                                      "p_max": _SYNTHETIC_P_YES,
                                      "spread": 0.0,
                                      "usable_sites": len(sites)}}
    return result


def _resolve_thresholds(environ, calibration):
    """(loaded|None, source, error|None) — the NUMBAT_THRESHOLDS chain.

    An env-set file that fails to load is REPORTED, never silently replaced
    (owner authority law): the error lands in the payload and the shipped
    gate priors carry the probe. An unset env falls to an optional committed
    calibration_thresholds.json beside this file; absent both, the shipped
    priors stand and the payload says so.
    """
    env_path = (environ.get(calibration.THRESHOLDS_ENV) or "").strip()
    if env_path:
        try:
            return calibration.load_thresholds(env_path), \
                "env %s -> %s" % (calibration.THRESHOLDS_ENV, env_path), None
        except ValueError as err:
            return None, "shipped gate priors (env file failed)", \
                "%s: %s" % (type(err).__name__, err)
    if os.path.exists(_THRESHOLDS_FILE_DEFAULT):
        try:
            return calibration.load_thresholds(_THRESHOLDS_FILE_DEFAULT), \
                "committed %s" % os.path.basename(_THRESHOLDS_FILE_DEFAULT), None
        except ValueError as err:
            return None, "shipped gate priors (committed file failed)", \
                "%s: %s" % (type(err).__name__, err)
    return None, "shipped gate priors (no thresholds file)", None


def gate_check(command, thresholds=None, environ=None, gate_mod=None,
               calibration_mod=None, types_mod=None, workspace="."):
    """Tool 1 body — deterministic, zero-model gate introspection."""
    try:
        gate = gate_mod if gate_mod is not None else _gate()
        calibration = (calibration_mod if calibration_mod is not None
                       else _calibration())
        types = types_mod if types_mod is not None else _jev_types()
        environ = environ if environ is not None else os.environ

        tier = gate.classify(command, workspace)
        deny = gate.deny_hit(command)
        if thresholds is not None:
            loaded, source, error = thresholds, "injected", None
        else:
            loaded, source, error = _resolve_thresholds(environ, calibration)
        effective = _merge_thresholds(loaded)
        outcome = gate.apply_policy(tier, _confident_organ(types),
                                    gate_mode="all", thresholds=loaded)
        return {
            "command": command,
            "tier": tier,
            "denylist": {"hit": deny is not None, "reason": deny},
            "thresholds": {"effective": effective, "loaded": loaded,
                           "source": source, "error": error},
            "synthetic_organ": {
                "sites": list(_SYNTHETIC_SITES),
                "authorize_p_yes": _SYNTHETIC_P_YES,
                "risk_score": _SYNTHETIC_RISK,
                "agreement": "unanimous yes — the strongest organ verdict "
                             "the ensemble can produce",
            },
            "policy_if_confident": {"decision": outcome.get("decision"),
                                    "reasons": outcome.get("reasons", [])},
            "note": ("read-only introspection — no model was asked and "
                     "nothing was executed; a synthetic confident organ is "
                     "probed, not a real decision"),
        }
    except Exception as err:  # noqa: BLE001 — fail open
        return {"error": "gate check failed: %s: %s"
                % (type(err).__name__, err), "command": command}


# ----------------------------------------------------------------- ledger --

LEDGER_TAIL_MAX = 500     # ?limit= clamped to 1..500 (the seam's ledger_tail law)


def _resolve_ledger_path(path, environ=None):
    """(path_str, source) — explicit path > env NUMBAT_MCP_LEDGER > env
    NUMBAT_LEDGER (the seam's own law) > the harness workspace rounds ledger."""
    environ = environ if environ is not None else os.environ
    if path:
        return str(path), "explicit path"
    for var in ("NUMBAT_MCP_LEDGER", "NUMBAT_LEDGER"):
        value = (environ.get(var) or "").strip()
        if value:
            return value, "env %s" % var
    return _paths.HARNESS_LEDGER_DEFAULT, \
        "default decision-harness workspace rounds ledger"


def ledger_recent(path=None, limit=20, environ=None, seam=None):
    """Tool 2 body — the tolerant recent-records tail over a JSONL ledger."""
    try:
        seam = seam if seam is not None else _seam()
        resolved, source = _resolve_ledger_path(path, environ)
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 20
        out = seam.ledger_tail(Path(resolved), limit)
        out["source"] = source
        out["limit"] = max(1, min(LEDGER_TAIL_MAX, limit))
        out["note"] = out.get("note") or (
            "ledger order (oldest first); corrupt lines and non-dict "
            "records are skipped by the seam's tolerant reader")
        return out
    except Exception as err:  # noqa: BLE001 — fail open
        return {"error": "ledger tail failed: %s: %s"
                % (type(err).__name__, err)}


def _hash_record(record):
    """jev_abi ledger.py's hash law, mirrored locally so first_break needs no
    private helper: sha256 over canonical JSON (sort_keys, ensure_ascii=False,
    separators (",", ":")) of the record WITHOUT its record_hash field."""
    body = {k: v for k, v in record.items() if k != "record_hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True,
                                     ensure_ascii=False,
                                     separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def ledger_verify(path=None, environ=None, ledger_mod=None):
    """Tool 3 body — tamper evidence: {ok, records, first_break}."""
    try:
        ledger = ledger_mod if ledger_mod is not None else _jev_ledger()
        resolved, source = _resolve_ledger_path(path, environ)
        p = Path(resolved)
        if not p.exists():
            return {"ok": True, "records": 0, "first_break": None,
                    "path": str(p), "exists": False, "source": source,
                    "note": "no ledger yet — an absent ledger is trivially "
                            "intact (jev_abi law)"}
        records = 0
        first_break = None
        line_no = 0
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line_no += 1
                line = raw.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    if first_break is None:
                        first_break = line_no
                    continue
                if (not isinstance(rec, dict)
                        or rec.get("record_hash") != _hash_record(rec)):
                    if first_break is None:
                        first_break = line_no
                    continue
                records += 1
        module_ok = bool(ledger.Ledger(str(p)).verify())
        return {"ok": module_ok and first_break is None,
                "records": records,
                "first_break": first_break,
                "path": str(p),
                "exists": True,
                "source": source,
                "note": ("first_break is the 1-based FILE line of the first "
                         "malformed / non-object / hash-mismatched line; "
                         "records counts the intact ones")}
    except Exception as err:  # noqa: BLE001 — fail open
        return {"error": "ledger verify failed: %s: %s"
                % (type(err).__name__, err)}


# ------------------------------------------------------- forecast / fleet --

def forecast(path=None, controller="jev_typed", seed=0, tasks=100, seam=None):
    """Tool 4 body — the /forecast projection, exactly the dock's shape."""
    try:
        seam = seam if seam is not None else _seam()
        out = seam.forecast_report(path, controller, seed, tasks)
        out["source"] = ("qa/numbat-godot/server.py forecast_report over "
                         "qa/jev-unix/jev_os_gym/forecast.py")
        return out
    except Exception as err:  # noqa: BLE001 — fail open
        return {"error": "forecast failed: %s: %s"
                % (type(err).__name__, err)}


# SPEC-36 §3.2's tier vocabulary, cited from fleet_registry's own docstring.
_TIER_TABLE = {
    "R0": "observe — read-only; no approval needed, always runs",
    "R1": "mutation on the declaring host — auto-runs only under the "
          "existing floors (p_yes >= 0.90 AND risk <= 2, watchdog_policy)",
    "R2": "cross-machine effect — NEVER auto-runs; requires owner approval "
          "through a registered escalation organ, else skip",
    "R3": "destructive — UNREGISTRABLE; the registry refuses the declaration",
}


def fleet_status(registry=None):
    """Tool 5 body — the 8 organs + tier table + capacity (declarations only).

    `make` is stripped (a callable is not JSON and is never called here):
    instantiating an organ would be an act, and this tool reports, not acts.
    """
    try:
        reg = registry if registry is not None else _fleet()
        organs = []
        counts_kind = {}
        counts_tier = {}
        for name, decl in reg.organs().items():
            row = {k: v for k, v in decl.items() if k != "make"}
            organs.append(row)
            counts_kind[str(decl.get("kind"))] = \
                counts_kind.get(str(decl.get("kind")), 0) + 1
            counts_tier[str(decl.get("risk_tier"))] = \
                counts_tier.get(str(decl.get("risk_tier")), 0) + 1
        return {
            "organs": organs,
            "organ_count": len(organs),
            "counts": {"by_kind": counts_kind, "by_tier": counts_tier},
            "tiers": _TIER_TABLE,
            "tier_vocabulary": list(reg.TIERS),
            "capacity": dict(reg.HOST_CAPACITY),
            "source": "qa/fleet/fleet_registry.py (read-only import; "
                      "declarations only — no organ instantiated, no "
                      "health probe run, no network)",
        }
    except Exception as err:  # noqa: BLE001 — fail open
        return {"error": "fleet registry unavailable: %s: %s"
                % (type(err).__name__, err),
                "note": "organs, tiers and capacity are unknown — the "
                        "registry import failed"}


def telegram_state(path=None, now=None, seam=None):
    """Tool 6 body — the tg-ledger projection (fixture default, env override
    honored inside the seam via NUMBAT_TG_LEDGER)."""
    try:
        seam = seam if seam is not None else _seam()
        out = seam.telegram_report(path=path, now=now)
        out["source"] = ("qa/numbat-godot/server.py telegram_report over the "
                         "tg-ledger shape (SPEC-37 §3.2); default "
                         "numbat-godot/tests/telegram_fixture.jsonl, env "
                         "NUMBAT_TG_LEDGER overrides")
        return out
    except Exception as err:  # noqa: BLE001 — fail open
        return {"error": "telegram state failed: %s: %s"
                % (type(err).__name__, err)}


# -------------------------------------------------------------- escalation --

TGD_SOCKET_ENV = "NUMBAT_TGD_SOCKET"
TGD_TCP_ENV = "NUMBAT_TGD_TCP"
TGD_TOKEN_ENV = "NUMBAT_TGD_TOKEN"
TGD_TOKEN_FILE_ENV = "NUMBAT_TGD_TOKEN_FILE"

# tgdclient.c TGD_SEND_SLACK law: the receipt needs the daemon's own window
# plus transport slack; this is a RECEIPT call, never an approval poll.
ESCALATION_DEADLINE_S = 30.0
ESCALATION_TIMEOUT_S = 600       # told to the daemon as timeout_s
COMMAND_CAP = 1023               # tgdaemon.c's text cap — refuse, never truncate
NEVER_APPROVE_NOTE = "a human decides; this tool cannot approve"
LANE_NOT_CONFIGURED = "escalation lane not configured"

HEX_DIGITS = set("0123456789abcdefABCDEF")
ESCALATABLE_TIERS = ("R0", "R1", "R2")


class TokenRefused(Exception):
    """The token file is not a hex token — refuse rather than send garbage
    into the auth lane (the tgdclient.c / tg_interactive.py law)."""


class DaemonRefused(Exception):
    """The daemon answered ok:false (rate limit, no bound chat, ...)."""


def _read_token_file(token_file):
    """Hex-only token from `token_file`, or TokenRefused. The value is
    returned to the auth lane only — never logged, never returned."""
    with open(token_file, "r", encoding="utf-8", errors="replace") as fh:
        token = fh.read().strip()
    if not token or len(token) > 64 or not set(token) <= HEX_DIGITS:
        raise TokenRefused("token file is not a hex token (refusing)")
    return token


def _open_socket(socket_path, tcp):
    """The transport: TCP wins (Rog's CPython has no AF_UNIX; the daemon
    runs on Lappy), AF_UNIX where the platform has it, honest OSError else."""
    if tcp:
        host, port = tcp
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect((host, int(port)))
        return s
    if not hasattr(socket, "AF_UNIX"):
        raise OSError("AF_UNIX is not available in this Python (Windows) — "
                      "set %s host:port to reach numbat-telegramd" % TGD_TCP_ENV)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(socket_path)
    return s


class TgdLink:
    """One NDJSON client connection speaking tgdclient.c's wire shapes.

    First line {"auth": token} where a token exists (always written by the
    daemon beside the socket on Windows); requests are flat form
    {"id": N, "method": ..., params...}; responses echo the id. ONLY
    send_escalation is spoken here — poll_approval is deliberately NOT
    exposed: this lane can ASK, never ANSWER.
    """

    def __init__(self, socket_path, tcp=None, token=None, token_file=None,
                 open_socket=None, log=None):
        self.socket_path = socket_path
        self.tcp = tcp
        self._token = token
        self._token_file = token_file
        self._open_socket = open_socket or _open_socket
        self._log = log or (lambda msg: None)
        self.sock = None
        self._buf = b""
        self._next_id = 1
        self._seed = os.urandom(8).hex()   # connection-lifetime nonce tag
        self._seq = 0

    def next_nonce(self):
        """Per-connection anti-replay nonce: seed + sequence (tgdclient.c
        next_nonce's shape; os.urandom instead of wall seconds)."""
        nonce = "%s-%d" % (self._seed, self._seq)
        self._seq += 1
        return nonce

    def connect(self):
        if self._token is None and self._token_file:
            try:
                self._token = _read_token_file(self._token_file)
            except FileNotFoundError:
                # No token file: legal where the daemon authenticates by
                # peer credentials (Linux AF_UNIX) — no auth line is sent.
                self._log("no token file beside the socket — relying on "
                          "peer-credential auth")
        self.sock = self._open_socket(self.socket_path, self.tcp)
        self._buf = b""
        if self._token:
            resp = self.rpc({"auth": self._token},
                            deadline_s=ESCALATION_DEADLINE_S)
            if not (resp.get("ok") and resp.get("auth") == "ok"):
                raise DaemonRefused("daemon refused the token")

    def rpc(self, params, deadline_s=ESCALATION_DEADLINE_S):
        """Send one flat-form line, read ONE answer line."""
        if self.sock is None:
            raise ConnectionError("no daemon connection")
        req = {"id": self._next_id}
        self._next_id += 1
        req.update(params)
        self.sock.settimeout(max(1.0, float(deadline_s)))
        self.sock.sendall((json.dumps(req, separators=(",", ":")) + "\n")
                          .encode("utf-8"))
        while b"\n" not in self._buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("daemon closed the connection (EOF)")
            self._buf += chunk
        line, _, self._buf = self._buf.partition(b"\n")
        try:
            resp = json.loads(line.decode("utf-8", "replace"))
        except ValueError as err:
            raise DaemonRefused("daemon line was not JSON: %s" % err) from err
        if not isinstance(resp, dict):
            raise DaemonRefused("daemon line was not a JSON object")
        return resp

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self._buf = b""


def _default_link_factory(socket_path, tcp, token, token_file):
    return TgdLink(socket_path=socket_path, tcp=tcp, token=token,
                   token_file=token_file)


def _parse_tcp(spec):
    """(host, port) from "host:port", or None; ValueError on garbage."""
    spec = (spec or "").strip()
    if not spec:
        return None
    host, _, port = spec.rpartition(":")
    if not host or not port:
        raise ValueError("%s must be host:port, got %r" % (TGD_TCP_ENV, spec))
    return host, int(port)


def _scrub(obj, secrets):
    """Replace any accidental secret occurrence in every returned string."""
    if isinstance(obj, str):
        for secret in secrets:
            if secret:
                obj = obj.replace(secret, "<redacted>")
        return obj
    if isinstance(obj, dict):
        return {k: _scrub(v, secrets) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub(v, secrets) for v in obj]
    return obj


def _escalation_env(environ):
    """(socket_path, tcp, token, token_file, token_secrets) from the env.

    Credentials are read and kept, never printed (the resolve_config law of
    tg_interactive.py); `token_secrets` feeds the output scrubber.
    """
    environ = environ if environ is not None else os.environ
    socket_path = (environ.get(TGD_SOCKET_ENV) or "").strip()
    tcp = _parse_tcp(environ.get(TGD_TCP_ENV))
    token = environ.get(TGD_TOKEN_ENV) or None
    token_file = environ.get(TGD_TOKEN_FILE_ENV) or \
        ((socket_path + ".token") if socket_path else None)
    secrets = [s for s in (token, ) if s]
    return socket_path, tcp, token, token_file, secrets


def escalate(command, tier_hint=None, environ=None, link_factory=None,
             timeout_s=ESCALATION_TIMEOUT_S, gate_mod=None):
    """Tool 7 body — FILE an escalation request; never answer it.

    Denied outright, without touching the transport: empty commands, commands
    over the daemon's text cap (never truncate — the hash must match the text
    a human approves), denylisted commands (the gate's deterministic DENY
    cannot be escalated: no owner click can authorize a format either, F-1)
    and non-escalatable tiers. Unconfigured lane (env unset) is an honest
    error, never a network attempt.
    """
    try:
        gate = gate_mod if gate_mod is not None else _gate()
        socket_path, tcp, token, token_file, secrets = \
            _escalation_env(environ)
        tier = str(tier_hint or "").strip().upper() or "R1"

        def denied(error, **extra):
            out = {"filed": False, "error": error,
                   "note": NEVER_APPROVE_NOTE}
            out.update(extra)
            return _scrub(out, secrets)

        if not isinstance(command, str) or not command.strip():
            return denied("empty command — nothing to file")
        deny = gate.deny_hit(command)
        tier_classified = gate.classify(command, ".")
        command_hash = hashlib.sha256(command.encode("utf-8")).hexdigest()
        if len(command) > COMMAND_CAP:
            return denied("command is %d chars — the daemon's text cap is "
                          "%d; refusing (never truncate: the hash must "
                          "match the text a human approves)"
                          % (len(command), COMMAND_CAP))
        if deny is not None:
            return denied("denylisted command (%s) — the gate's "
                          "deterministic DENY cannot be escalated for "
                          "approval (F-1: no owner click can authorize it)"
                          % deny, tier="R3", tier_classified=tier_classified)
        if tier not in ESCALATABLE_TIERS:
            return denied("tier_hint %r is not escalatable — %s only; R3 "
                          "is deterministic DENY" % (tier_hint,
                                                     "/".join(ESCALATABLE_TIERS)),
                          tier=tier, tier_classified=tier_classified)
        if not socket_path:
            return denied("%s — set %s (and %s on Windows: this Python has "
                          "no AF_UNIX) to file requests with "
                          "numbat-telegramd" % (LANE_NOT_CONFIGURED,
                                                TGD_SOCKET_ENV, TGD_TCP_ENV),
                          tier=tier, tier_classified=tier_classified,
                          command_hash=command_hash)
        try:
            factory = link_factory if link_factory is not None \
                else _default_link_factory
            link = factory(socket_path=socket_path, tcp=tcp, token=token,
                           token_file=token_file)
            link.connect()
            params = {"method": "send_escalation",
                      "command": command,
                      "command_hash": command_hash,
                      "tier": tier,
                      "timeout_s": int(timeout_s),
                      "nonce": link.next_nonce()}
            resp = link.rpc(params, deadline_s=ESCALATION_DEADLINE_S)
            link.close()
        except (TokenRefused, DaemonRefused, ConnectionError, TimeoutError,
                OSError, ValueError) as err:
            return denied("escalation not filed: %s: %s"
                          % (type(err).__name__, err),
                          tier=tier, tier_classified=tier_classified,
                          command_hash=command_hash)
        if not (isinstance(resp, dict) and resp.get("ok") is True):
            reason = resp.get("error") if isinstance(resp, dict) else resp
            return denied("send_escalation refused: %s" % (reason,),
                          tier=tier, tier_classified=tier_classified,
                          command_hash=command_hash)
        out = {"filed": True,
               "esc_id": resp.get("esc_id"),
               "message_id": resp.get("message_id"),
               "tier": tier,
               "tier_classified": tier_classified,
               "command_hash": command_hash,
               "hash8": (command_hash or "")[:8],
               "decision": "pending",
               "note": NEVER_APPROVE_NOTE + " — poll_approval is "
                       "deliberately not exposed: this tool can ASK, never "
                       "ANSWER; watch numbat_telegram_state for the open "
                       "escalation and the human's resolution"}
        return _scrub(out, secrets)
    except Exception as err:  # noqa: BLE001 — fail open
        return {"filed": False, "error": "escalation failed: %s: %s"
                % (type(err).__name__, err), "note": NEVER_APPROVE_NOTE}


# ------------------------------------------------------------ MCP wrappers
# Thin: JSON in, JSON out, blocking work off-loop. The tool docstrings are
# what the attaching Claude sees — they carry the laws.

@mcp.tool()
def numbat_gate_check(command: str) -> str:
    """DETERMINISTIC, zero-model gate introspection: how the Numbat kernel
    would treat this command.

    Returns JSON with the kernel gate's risk tier (R0 read-only / R1
    workspace-write / R2 network-outside-unknown / R3 destructive), the
    static denylist verdict, the loaded per-tier allow thresholds
    (NUMBAT_THRESHOLDS env, else a committed calibration_thresholds.json
    beside the server, else gate.py's shipped priors 0.85/0.85/0.95 — every
    step named in thresholds.source), and policy_if_confident: what
    apply_policy would decide if ALL THREE ensemble sites answered authorize
    p_yes 0.99 + risk safe (a SYNTHETIC probe, not a real decision — no
    model is asked, nothing is executed). Use it to see, before proposing,
    that e.g. a denylisted command is DENY even at maximum confidence.
    """
    return json.dumps(_run(gate_check, command))


@mcp.tool()
def numbat_ledger_recent(path: str | None = None, limit: int = 20) -> str:
    """Recent records from a jev_abi-style JSONL ledger (tolerant reader).

    Path resolution: explicit `path` > env NUMBAT_MCP_LEDGER > env
    NUMBAT_LEDGER > the decision-harness workspace rounds ledger (the live
    hash-chain ledger on this machine). Corrupt lines and non-dict records
    are skipped and counted, a missing file is "no ledger yet", never an
    error. Records come back in ledger order (oldest first) trimmed to
    {ts, round, decision, command, hash} — the dock's overview tail shape.
    limit is clamped to 1..500.
    """
    return json.dumps(_run(ledger_recent, path, limit))


@mcp.tool()
def numbat_ledger_verify(path: str | None = None) -> str:
    """Tamper evidence: re-verify a ledger's per-record hash chain.

    Walks every line with jev_abi's hash law (sha256 over the canonical JSON
    of the record without record_hash) AND calls jev_abi Ledger.verify()
    itself; ok is true only when both agree. Returns {ok, records (intact
    count), first_break (1-based FILE line of the first malformed /
    non-object / hash-mismatched line, else null), path, exists, source}.
    A missing ledger is trivially intact (exists:false) — the jev_abi law —
    and the payload says so. Same path resolution as numbat_ledger_recent.
    """
    return json.dumps(_run(ledger_verify, path))


@mcp.tool()
def numbat_forecast(path: str | None = None, controller: str = "jev_typed",
                    seed: int = 0, tasks: int = 100) -> str:
    """The JEV-NAV forecast projection — exactly the numbat-godot /forecast
    shape (READ-ONLY).

    prediction: the v1 linear EpisodePredictor for controller/seed/tasks;
    calibration: scored-forecast count, per-metric mean % error and mean
    MAPE (None until outcomes exist); history: the last 50 forecast records
    joined at read time with their outcomes (status pending|scored);
    pending: forecasts with no outcome yet; replay_digest: sha256 of the
    canonical history JSON — equal digests mean two reads saw the same
    frozen ledger. Ledger path: `path` > env NUMBAT_FORECAST_LEDGER > the
    gym's forecast_ledger.jsonl. A missing ledger is an empty history,
    never an error.
    """
    return json.dumps(_run(forecast, path, controller, seed, tasks))


@mcp.tool()
def numbat_fleet_status() -> str:
    """The Numbat fleet registry: all 8 declared organs + the tier table +
    per-host capacity (READ-ONLY import of qa/fleet/fleet_registry.py).

    Every organ carries name, kind (sensor/decider/actuator/escalation/
    executor), host, transport, risk_tier, escalation_path, health_probe,
    capacity and notes — declarations only: no organ is instantiated, no
    health probe runs, nothing executes, and `make` is stripped (a callable
    is never serialized). tiers restates SPEC-36 §3.2's deny-by-default
    vocabulary (R3 is unregistrable by design). counts summarize by kind
    and tier.
    """
    return json.dumps(_run(fleet_status))


@mcp.tool()
def numbat_telegram_state(path: str | None = None, now: float | None = None) -> str:
    """The Telegram lane's ledger projection (READ-ONLY): binding state,
    open escalations with server-side expiry math, recent human responses,
    refusal count, tagged timeline.

    Same shape as the numbat-godot /telegram endpoint: binding (replayed
    from chat-bind/chat-unbind records — the ledger is the truth), open
    (esc-open with no esc-resolved; expired + expires_in_s computed against
    `now` — pass now for a frozen, deterministic read), responses (esc_id,
    how, decision), refusals, proposals (text is NEVER ledgered — hashes
    only), timeline (VISION-8 §3C tags in words), counts per kind. Source:
    env NUMBAT_TG_LEDGER, else the committed telegram_fixture.jsonl snapshot
    (honestly labeled "fixture" in the payload — the live ledger lives on
    Lappy with numbat-telegramd).
    """
    return json.dumps(_run(telegram_state, path, now))


@mcp.tool()
def numbat_escalate(command: str, tier_hint: str | None = None) -> str:
    """FILE an escalation REQUEST for a human to decide — the gated ask.

    Speaks send_escalation to numbat-telegramd over its NDJSON socket
    (tgdclient.c wire shapes: auth token line, flat {"id", "method",
    "command", "command_hash", "tier", "timeout_s", "nonce"} request).
    Returns {filed, esc_id?, decision: "pending", command_hash, hash8, note}.

    THIS TOOL CANNOT APPROVE ANYTHING AND NEVER RETURNS A DECISION: it files
    the ask and stops. poll_approval is deliberately not exposed — a human
    answers in Telegram; watch numbat_telegram_state for the resolution.

    Refused outright (nothing filed, no daemon touched): empty commands,
    commands over the daemon's 1023-char text cap (never truncated — the
    sha256 command_hash must match the exact text a human approves),
    denylisted commands (the gate's deterministic DENY cannot be escalated —
    no owner click can authorize a format either) and tiers outside
    R0/R1/R2 (tier_hint defaults R1; R3 is refused by name).

    Lane config: env NUMBAT_TGD_SOCKET (AF_UNIX path) — unset by default, so
    the tool answers {"error": "escalation lane not configured"} honestly
    instead of pretending. NUMBAT_TGD_TCP host:port wins on Windows (this
    Python has no AF_UNIX; the daemon runs on Lappy). NUMBAT_TGD_TOKEN /
    NUMBAT_TGD_TOKEN_FILE carry the daemon token (hex-only or refused);
    credentials are scrubbed from every returned string and never printed.
    """
    return json.dumps(_run(escalate, command, tier_hint))


if __name__ == "__main__":
    mcp.run()
