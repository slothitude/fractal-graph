extends SceneTree
## TELEGRAM headless smoke — SPEC-35 §3.5 screen C (M5), verified without a seam.
##   godot --headless --path <project> --script res://telegram_smoke.gd
##
## Runs on the FIXTURE: the smoke reads tests/telegram_fixture.jsonl (the
## frozen snapshot of numbat-telegramd's tg-ledger.jsonl, SPEC-37 §3.2 shapes),
## hand-shapes the exact payload GET /telegram returns for it, and feeds it
## through the view's payload door — no server, no TDLib, no network. Checks:
## the LIVE law (cyan header, never amber REPLAY or blue PROJECTION), the
## three panes (list / timeline / info, VISION-8 §3C), the binding state
## rendered as BOUND/UNBOUND words with the console bind (never a DM), the
## VISION-8 taxonomy tags as WORDS (APPROVAL REQUEST / HUMAN COMMAND / AGENT
## MESSAGE / SYSTEM EVENT — text + colour, never colour alone, BIBLE 17), open
## escalations with hash8 + the server's expiry math (countdown and EXPIRED),
## recent responses with how + decision (rejections stay UNRESOLVED — the ask
## is still open), the refusal count, proposals hash-only "never executed",
## the honest FIXTURE-vs-LEDGER source badge (a frozen snapshot never dressed
## up as live), the honest empty and error states, render stability across a
## re-poll, polling that stops while hidden (BIBLE 16). Plus the dock:
## TELEGRAM opens from the toggle row and is mutually exclusive with the other
## five screens (six-way).
## Prints TELEGRAM PASS (exit 0) / TELEGRAM FAIL (exit 1).

const VIEW_SCRIPT := preload("res://addons/numbat/telegram_view.gd")
const VIEW_PATH := "res://addons/numbat/telegram_view.gd"
const DOCK_SCRIPT := preload("res://addons/numbat/numbat_dock.gd")
const FIXTURE_PATH := "res://tests/telegram_fixture.jsonl"

var _fails := 0


func _initialize() -> void:
	quit(_run())


func _check(cond: bool, what: String) -> void:
	if cond:
		print("  ok: %s" % what)
	else:
		_fails += 1
		printerr("  FAIL: %s" % what)


func _run() -> int:
	print("TELEGRAM smoke")
	_check_read_only_law()

	var view = VIEW_SCRIPT.new()
	view.name = "TelegramSmoke"
	root.add_child(view)
	view._build_ui()   # _ready does not fire for a tree that quits in _initialize

	var mode_label: Label = view.find_child("ModeLabel", true, false)
	_check(mode_label != null and view._chats_label != null
		and view._timeline_label != null and view._state_label != null
		and view._message != null and view._source_label != null,
		"view built header / source badge / three panes / message")
	_check(mode_label.text.contains("MODE: LIVE"), "mode header says MODE: LIVE")
	_check(mode_label.get_theme_color("font_color") == Color("#38d6d0"),
		"mode header is cyan (the LIVE look)")
	_check(mode_label.get_theme_color("font_color") != Color("#f3b65b")
		and mode_label.get_theme_color("font_color") != Color("#648db7"),
		"mode header is neither amber REPLAY nor blue PROJECTION")

	# -- the fixture door -------------------------------------------------------
	var fixture := _read_fixture()
	_check(not fixture.is_empty(), "tests/telegram_fixture.jsonl reads (the frozen snapshot)")
	_check(_fixture_kinds(fixture).has("chat-bind") and _fixture_kinds(fixture).has("esc-open")
		and _fixture_kinds(fixture).has("esc-resolved"),
		"the fixture carries the daemon's record kinds (chat-bind / esc-open / esc-resolved)")

	# -- the binding state (pane one) -------------------------------------------
	view.apply_telegram_payload(_payload(false))
	var chats: String = view._chats_label.get_parsed_text()
	_check(chats.contains("chat 987654321") and chats.contains("owner 424242"),
		"the bound chat renders with its id and owner")
	_check(chats.contains("BOUND") and chats.contains("console"),
		"the binding state is the word BOUND, bound by console (never a DM)")
	_check(chats.contains("UNBOUND"),
		"a bound-then-unbound chat stays listed as the word UNBOUND")
	_check(chats.contains("serving chat 987654321"),
		"the pane names the chat the daemon currently serves")

	# -- the timeline (pane two): taxonomy tags are WORDS ------------------------
	var tl: String = view._timeline_label.get_parsed_text()
	for tag in ["APPROVAL REQUEST", "HUMAN COMMAND", "AGENT MESSAGE", "SYSTEM EVENT"]:
		_check(tl.contains(tag), "the taxonomy tag renders as the word %s (BIBLE 17: never colour-only)" % tag)
	_check(tl.contains("d4e5f6a7") and tl.contains("R1"),
		"the esc-open line carries hash8 + tier (hashes only — no command text)")
	_check(tl.contains("rejected-wrong-tapper"),
		"rejections ride the stream as esc-responses (one per inbound act)")
	_check(tl.contains("never executed"),
		"owner free text says 'never executed' (hash only, SPEC-37 M6)")
	_check(tl.contains("rate-limited"),
		"door refusals ride the stream with their reason")

	# -- the state pane: open escalations, responses, refusals -------------------
	var st: String = view._state_label.get_parsed_text()
	_check(st.contains("OPEN ESCALATIONS (1)"),
		"exactly one open escalation (a rejection did NOT close esc#4)")
	_check(st.contains("esc#4") and st.contains("d4e5f6a7") and st.contains("R1"),
		"the open escalation renders esc id + hash8 + tier")
	_check(st.contains("expires in 240s"),
		"the countdown is the server's math, worded (not the view's clock)")
	_check(st.contains("tap-approve") and st.contains("APPROVED"),
		"a response leg reads how + decision (tap-approve → APPROVED)")
	_check(st.contains("silence-expiry") and st.contains("EXPIRED"),
		"silence-expiry reads EXPIRED (silence = DENY, word + colour)")
	_check(st.contains("rejected-r2-tap"),
		"the R2 tap rejection is visible (a tap can NEVER approve R2)")
	_check(st.contains("UNRESOLVED"),
		"a rejection without a resolution reads UNRESOLVED, not a guess")
	_check(st.contains("REFUSED: 2") and st.contains("rate-limited"),
		"the refusal count renders with the last reason")
	_check(st.contains("PROPOSALS: 2"),
		"the proposal count renders")
	_check(st.contains("23 records seen"),
		"the ledger tally names what was read (23 records seen)")

	# -- an expired-but-open escalation: honest, red, worded ---------------------
	view.apply_telegram_payload(_payload(true))
	st = view._state_label.get_parsed_text()
	_check(st.contains("EXPIRED 60s ago"),
		"an expired-but-unresolved escalation says EXPIRED with the age")
	_check(st.contains("OPEN ESCALATIONS (1)"),
		"expiry does not invent a resolution — it is still open")

	# -- the source badge: FIXTURE is never dressed up as live -------------------
	var src_badge: Label = view._source_label
	_check(src_badge.text.contains("FIXTURE") and src_badge.text.contains("not live"),
		"a fixture payload badges SOURCE: FIXTURE (frozen snapshot — not live)")
	_check(src_badge.get_theme_color("font_color") == Color("#f3b65b"),
		"the fixture badge is amber (warning: this is a snapshot)")
	view.apply_telegram_payload(_payload(false, "ledger"))
	_check(src_badge.text.contains("LEDGER"),
		"a live-path payload badges SOURCE: LEDGER")
	_check(src_badge.get_theme_color("font_color") == Color("#38d6d0"),
		"the ledger badge is cyan (live information)")
	view.apply_telegram_payload(_payload(false))
	_check(src_badge.text.contains("FIXTURE"),
		"the badge follows each payload (no stale source claims)")

	# -- pooled rendering: a re-poll never rebuilds ------------------------------
	var tl_before: String = view._timeline_label.get_parsed_text()
	var chats_before: String = view._chats_label.get_parsed_text()
	view.apply_telegram_payload(_payload(false))
	_check(view._timeline_label.get_parsed_text() == tl_before
		and view._chats_label.get_parsed_text() == chats_before,
		"the same payload renders byte-identical text (pooled panes, BIBLE 16)")

	# -- the honest empty state ---------------------------------------------------
	view.apply_telegram_payload({})
	_check(view._message.visible
		and view._message.get_parsed_text().contains("no telegram ledger yet")
		and view._message.get_parsed_text().contains("nothing invented"),
		"an empty payload renders the honest empty state, not zeros")
	_check(view._chats_label.get_parsed_text().is_empty()
		and view._timeline_label.get_parsed_text().is_empty(),
		"the panes go quiet while the empty state shows (no stale data)")

	# -- fail-open display ---------------------------------------------------------
	view.apply_telegram_payload({"error": "telegram report failed: RuntimeError: simulated"})
	_check(view._message.visible
		and view._message.get_parsed_text().contains("telegram unavailable"),
		"an error payload renders as text ('telegram unavailable'), never a crash")

	# -- BIBLE 16: hidden means no work ---------------------------------------------
	var t0: float = view._tg_timer
	view.visible = false
	view._process(5.0)
	_check(view._tg_timer == t0 and not view._tg_busy,
		"hidden: the timer does not advance and no poll fires")

	# -- feed strings are data, not markup -------------------------------------------
	var hostiled := _payload(false)
	hostiled["refusals"] = {"count": 1, "last_reason": "[b]not markup[/b]", "last_ts": 1797310760}
	hostiled["timeline"] = [{"ts": 1797310760, "kind": "refused", "tag": "SYSTEM EVENT",
		"chat_id": 111122233, "reason": "[b]not markup[/b]"}]
	view.apply_telegram_payload(hostiled)
	_check(view._state_label.get_parsed_text().contains("[b]not markup[/b]")
		and view._timeline_label.get_parsed_text().contains("[b]not markup[/b]"),
		"a feed string containing bbcode renders as literal text, not markup")

	_check(mode_label.text.contains("MODE: LIVE"),
		"mode is still LIVE after data lands (the law)")

	# -- the dock: six-way mutual exclusion --------------------------------------------
	var dock = DOCK_SCRIPT.new()
	dock.name = "DockSmoke"
	root.add_child(dock)
	if dock._objective_edit == null:
		dock._ready()   # _ready does not fire for a tree that quits in _initialize
	_check(dock._telegram_btn != null and dock._telegram_btn.toggle_mode,
		"dock has a TELEGRAM toggle button in the row")
	dock._telegram_btn.button_pressed = true
	_check(dock._telegram_view != null and dock._telegram_view.visible,
		"toggling TELEGRAM opens the escalation channel over the dock")
	dock._chronicle_btn.button_pressed = true
	_check(dock._chronicle_view.visible and _hidden(dock._telegram_view)
		and _hidden(dock._nodes_view),
		"toggling CHRONICLE hides TELEGRAM (six-way exclusion)")
	dock._overview_btn.button_pressed = true
	_check(dock._overview_view.visible and _hidden(dock._chronicle_view)
		and _hidden(dock._telegram_view),
		"toggling OVERVIEW hides CHRONICLE and TELEGRAM")
	dock._nav_btn.button_pressed = true
	_check(dock._nav_view.visible and _hidden(dock._overview_view)
		and _hidden(dock._telegram_view),
		"toggling NAV hides OVERVIEW and TELEGRAM")
	dock._approvals_btn.button_pressed = true
	_check(dock._approvals_view.visible and _hidden(dock._nav_view)
		and _hidden(dock._telegram_view),
		"toggling APPROVALS hides NAV and TELEGRAM")
	dock._nodes_btn.button_pressed = true
	_check(dock._nodes_view.visible and _hidden(dock._approvals_view)
		and _hidden(dock._telegram_view),
		"toggling NODES hides APPROVALS and TELEGRAM")
	dock._telegram_btn.button_pressed = true
	_check(dock._telegram_view.visible and _hidden(dock._nodes_view)
		and _hidden(dock._approvals_view) and _hidden(dock._nav_view)
		and _hidden(dock._chronicle_view) and _hidden(dock._overview_view),
		"toggling TELEGRAM hides NODES / APPROVALS / NAV / CHRONICLE / OVERVIEW (all six exclusive)")

	var code := 1 if _fails > 0 else 0
	# A headless run never iterates a frame, so queue_free'd panes would leak
	# RIDs into stderr — free the whole harness immediately instead.
	view.free()
	dock.free()
	print("TELEGRAM %s" % ("PASS" if _fails == 0 else "FAIL"))
	return code


## Null-safe "not on screen": a sibling cover that was never opened has no
## view instance yet, and that counts as hidden (lazy creation).
func _hidden(v) -> bool:
	return v == null or not v.visible


## The read-only law, checked in source: the view must never POST. Only
## APPROVALS may relay, and only /approval (SPEC-35 §6).
func _check_read_only_law() -> void:
	var fa := FileAccess.open(VIEW_PATH, FileAccess.READ)
	if fa == null:
		_check(false, "cannot read %s" % VIEW_PATH)
		return
	var src := fa.get_as_text()
	for banned in ["METHOD_POST", "/approval", "/propose", "/objective", "/apply", "/push"]:
		_check(not src.contains(banned), "read-only law: never posts \"%s\"" % banned)


# ------------------------------------------------------------------ payloads
# The exact shape GET /telegram returns (server.py telegram_report) for the
# fixture, hand-shaped from the same 23 records — no server, no network.

func _read_fixture() -> Dictionary:
	var fa := FileAccess.open(FIXTURE_PATH, FileAccess.READ)
	if fa == null:
		return {}
	var rows: Array = []
	for ln in fa.get_as_text().split("\n"):      # a JSONL ledger: one per line
		ln = ln.strip_edges()
		if ln.is_empty():
			continue
		var parsed = JSON.parse_string(ln)
		if typeof(parsed) == TYPE_DICTIONARY:
			rows.append(parsed)
	var kinds: Array = []
	for r in rows:
		if (r as Dictionary).has("kind"):
			kinds.append(str((r as Dictionary)["kind"]))
	return {"rows": rows, "kinds": kinds}


func _fixture_kinds(fixture: Dictionary) -> Array:
	return fixture.get("kinds", [])


func _payload(expired: bool, source := "fixture") -> Dictionary:
	var t_bind := 1797224400          # the fixture's chat-bind ts
	var t0 := 1797310800              # the fixture's snapshot moment
	var chats: Array = [
		{"chat_id": 987654321, "owner_user_id": 424242, "bound_at": t_bind,
			"bound_by": "console", "state": "bound"},
		{"chat_id": 555000111, "owner_user_id": 424242, "bound_at": t0 - 20,
			"bound_by": "console", "state": "unbound"}]
	var open: Array = [{
		"esc_id": 4, "chat_id": 987654321, "hash8": "d4e5f6a7", "tier": "R1",
		"opened_ts": t0 - 150, "expires_at": t0 + 240,
		"expired": expired, "expires_in_s": (-60 if expired else 240)}]
	var responses: Array = [
		{"ts": t0 - 2380, "esc_id": 1, "how": "tap-approve", "nonce_spent": true,
			"decision": "approved"},
		{"ts": t0 - 1500, "esc_id": 2, "how": "silence-expiry", "nonce_spent": true,
			"decision": "expired"},
		{"ts": t0 - 1150, "esc_id": 3, "how": "rejected-r2-tap", "nonce_spent": false,
			"decision": "approved"},
		{"ts": t0 - 1000, "esc_id": 3, "how": "typed-confirm", "nonce_spent": true,
			"decision": "approved"},
		{"ts": t0 - 60, "esc_id": 4, "how": "rejected-wrong-tapper", "nonce_spent": false,
			"decision": null}]
	var timeline: Array = [
		{"ts": t_bind, "kind": "chat-bind", "tag": "SYSTEM EVENT",
			"chat_id": 987654321, "bound_by": "console"},
		{"ts": t0 - 2378, "kind": "notify-sent", "tag": "AGENT MESSAGE",
			"chat_id": 987654321, "esc_id": 1, "decision": "approved"},
		{"ts": t0 - 500, "kind": "proposal-in", "tag": "HUMAN COMMAND",
			"chat_id": 987654321, "proposal_id": 1,
			"text_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
		{"ts": t0 - 150, "kind": "esc-open", "tag": "APPROVAL REQUEST",
			"chat_id": 987654321, "esc_id": 4, "hash8": "d4e5f6a7", "tier": "R1"},
		{"ts": t0 - 60, "kind": "esc-response", "tag": "HUMAN COMMAND",
			"chat_id": 987654321, "esc_id": 4, "how": "rejected-wrong-tapper"},
		{"ts": t0 - 50, "kind": "refused", "tag": "SYSTEM EVENT",
			"chat_id": 111122233, "reason": "unbound-chat"},
		{"ts": t0 - 40, "kind": "refused", "tag": "SYSTEM EVENT",
			"reason": "rate-limited"},
		{"ts": t0 - 10, "kind": "chat-unbind", "tag": "SYSTEM EVENT",
			"chat_id": 555000111, "bound_by": "console"}]
	return {
		"path": FIXTURE_PATH, "exists": true, "source": source,
		"note": "fixture snapshot — the live tg-ledger.jsonl lives on Lappy",
		"now": float(t0),
		"records_seen": 23, "records_skipped": 0,
		"counts": {"chat-bind": 2, "chat-unbind": 1, "esc-open": 4,
			"esc-response": 5, "esc-resolved": 3, "notify-sent": 3,
			"proposal-in": 2, "digest-sent": 1, "refused": 2},
		"binding": {"chat_id": 987654321, "owner_user_id": 424242,
			"bound_at": t_bind, "bound_by": "console", "state": "bound"},
		"chats": chats, "open": open, "responses": responses,
		"refusals": {"count": 2, "last_reason": "rate-limited", "last_ts": t0 - 40},
		"proposals": {"count": 2, "last": {"proposal_id": 2, "chat_id": 987654321,
			"text_hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
			"ts": t0 - 400}},
		"timeline": timeline,
	}
