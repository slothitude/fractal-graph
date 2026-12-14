extends SceneTree
## APPROVALS headless smoke — SPEC-35 §3.1 screen E (the authority centre),
## verified without a seam.
##   godot --headless --path <project> --script res://approvals_smoke.gd
##
## Feeds the view the exact payloads GET /events returns (canned: pending,
## approved, denied, stale-id) plus the server's pending map, and checks:
## the LIVE law (cyan header, never amber REPLAY or blue PROJECTION), the
## honest empty states, buttons disabled with nothing pending, the card
## fields (command in monospace, md5[:8] digest, tier, p, round), the
## AUTHORITY LAW (a click relays POST /approval {id, approved} and the card
## flips ONLY when the confirming approval event arrives — the 200 never
## decides), the 409 law (a refused relay surfaces as an error, never as
## success), stale superseded cards, duplicate delivery, and polling that
## stops while hidden (BIBLE 16).
##
## THE SOURCE SCAN, with ONE relaxation: this is the deck's only screen
## allowed to POST — exactly one transport call, always /approval, and no
## other seam path anywhere in the source.
##
## NOTE on the transport: a request fired before the tree is inside prints a
## Godot ERROR to stderr, so (like every smoke here) this one never lets the
## transport fire. The relay is verified at contract level instead: payload
## shape, button wiring, the guards, and the response doors. The live
## end-to-end stays gate_stub.py's job (propose -> approve -> apply).
##
## Prints APPROVALS PASS (exit 0) / APPROVALS FAIL (exit 1).

const VIEW_SCRIPT := preload("res://addons/numbat/approvals_view.gd")
const VIEW_PATH := "res://addons/numbat/approvals_view.gd"
const DOCK_SCRIPT := preload("res://addons/numbat/numbat_dock.gd")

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
	print("APPROVALS smoke")
	_check_authority_law()

	var view = VIEW_SCRIPT.new()
	view.name = "ApprovalsSmoke"
	root.add_child(view)
	view._build_ui()   # _ready does not fire for a tree that quits in _initialize

	var mode_label: Label = view.find_child("ModeLabel", true, false)
	_check(mode_label != null and view._cards_label != null
		and view._approve_btn != null and view._deny_btn != null
		and view._relay_label != null and view._count_label != null,
		"view built header / relay row / cards / counts")
	_check(mode_label.text.contains("MODE: LIVE"), "mode header says MODE: LIVE")
	_check(mode_label.get_theme_color("font_color") == Color("#38d6d0"),
		"mode header is cyan (the LIVE look)")
	_check(mode_label.get_theme_color("font_color") != Color("#f3b65b")
		and mode_label.get_theme_color("font_color") != Color("#648db7"),
		"mode header is neither amber REPLAY nor blue PROJECTION")

	# -- idle: nothing pending ------------------------------------------------
	_check(view._approve_btn.disabled and view._deny_btn.disabled,
		"buttons disabled with nothing pending (mirrors the dock)")
	_check(view._cards_label.get_parsed_text().contains("no approvals yet"),
		"honest empty state, not zeros that look like facts")
	view._on_approve_pressed()
	_check(view._relay_label.text.contains("gate is idle")
		and view._relay_label.text.contains("nothing sent"),
		"a click with nothing pending sends nothing")

	# -- the pending door -----------------------------------------------------
	view.apply_events_payload(_arm_payload(7, "curl example.com", "R1", 0.88, 4))
	_check(view._armed_id == 7, "the server's pending map arms id 7")
	_check(not view._approve_btn.disabled and not view._deny_btn.disabled,
		"buttons arm with a pending approval")
	var cards: String = view._cards_label.get_parsed_text()
	_check(cards.contains("PENDING id=7"), "a pending card renders")
	_check(cards.contains("tier=R1") and cards.contains("p=0.88")
		and cards.contains("round 4"), "the card carries tier / p / round")
	_check(cards.contains("curl example.com"), "the full command renders")
	_check(cards.contains("#%s" % "curl example.com".md5_text().substr(0, 8)),
		"the command's md5[:8] digest renders beside it")
	_check(cards.contains("armed on the server"),
		"the card names its evidence (who armed it, what a click does)")

	# -- the relay contract (BIBLE 9D: the click never decides) ---------------
	_check(view._approval_payload(view._armed_id, true)
		== {"id": 7, "approved": true},
		"a click relays POST /approval with the armed id (payload contract)")
	_check(view._approve_btn.pressed.is_connected(view._on_approve_pressed)
		and view._deny_btn.pressed.is_connected(view._on_deny_pressed),
		"the buttons are wired to the relay")
	view._post_busy = true
	view._on_deny_pressed()
	_check(view._relay_label.text.contains("nothing sent"),
		"a second relay while one is in flight sends nothing")
	view._post_busy = false
	view._on_approval_response(HTTPRequest.RESULT_SUCCESS, 200,
		PackedStringArray(), _json_bytes({"ok": true, "id": 7, "approved": true}))
	_check(view._relay_label.text.contains("accepted")
		and view._relay_label.text.contains("when its approval event arrives"),
		"a 200 is reported as 'accepted', never as 'approved'")
	_check(view._pending_cards.size() == 1,
		"a 200 does NOT decide the card (the click is not the decision)")
	# post-relay state (the transport itself cannot fire offline — see header)
	view._awaiting_id = 7
	view.apply_events_payload({"events": [], "last": 7, "pending": {}})
	_check(view._armed_id == -1 and view._approve_btn.disabled,
		"the server clearing its pending map disarms the relay")
	var awaiting: String = view._cards_label.get_parsed_text()
	_check(awaiting.contains("PENDING id=7")
		and awaiting.contains("relayed to the server"),
		"the relayed card stays PENDING (awaiting), never flips on the click")

	# -- the confirming event is the only flip --------------------------------
	view.apply_events_payload(_confirm_payload(7, true))
	_check(view._decided.size() == 1 and view._pending_cards.is_empty(),
		"the approval event moves the card to DECIDED")
	var decided_txt: String = view._cards_label.get_parsed_text()
	_check(decided_txt.contains("APPROVED id=7")
		and decided_txt.contains("confirmed APPROVED by the server"),
		"the decided card reads APPROVED with its evidence line")
	_check(view._relay_label.text.contains("confirmed APPROVED"),
		"the relay note reports the confirmation")

	# -- a denial --------------------------------------------------------------
	view.apply_events_payload(_arm_payload(11, "rm -rf /tmp/y", "R2", 0.44, 6))
	view.apply_events_payload(_confirm_payload(11, false))
	var denied_txt: String = view._cards_label.get_parsed_text()
	_check(denied_txt.contains("DENIED id=11")
		and denied_txt.contains("confirmed DENIED by the server"),
		"an approved:false event reads DENIED (word + colour, never colour-only)")

	# -- the 409 law: a refused relay is an error, never a success -------------
	view.apply_events_payload(_stale_payload())
	_check(view._armed_id == 9, "a newer request holds the gate (armed id 9)")
	var stale_txt: String = view._cards_label.get_parsed_text()
	_check(stale_txt.contains("STALE id=5") and stale_txt.contains("superseded"),
		"the superseded request renders STALE with the reason")
	_check(stale_txt.contains("PENDING id=9"),
		"the armed request still renders PENDING")
	_check(view._approval_payload(view._armed_id, false)
		== {"id": 9, "approved": false},
		"the relay targets the armed id, never the stale one")
	var decided_before: int = view._decided.size()
	view._on_approval_response(HTTPRequest.RESULT_SUCCESS, 409,
		PackedStringArray(), _json_bytes({"ok": false, "error": "no such pending approval"}))
	_check(view._relay_label.text.contains("409")
		and view._relay_label.text.contains("REFUSED")
		and view._relay_label.text.contains("nothing was approved"),
		"a stale id surfaces the 409 as an error, never as success")
	_check(view._decided.size() == decided_before,
		"the refused relay decided nothing (DECIDED unchanged)")

	# -- duplicate delivery + decision history --------------------------------
	view.apply_events_payload(_stale_payload())
	_check(view._pending_cards.size() == 2 and view._decided.size() == decided_before,
		"re-delivered events do not duplicate cards (BIBLE 12)")
	view.apply_events_payload(_confirm_payload(42, true))
	var history_txt: String = view._cards_label.get_parsed_text()
	_check(view._decided.size() == decided_before + 1
		and history_txt.contains("APPROVED id=42"),
		"an approval for an unseen id lands as decision history, with evidence")

	# -- commands are data, not markup -----------------------------------------
	view.apply_events_payload(_arm_payload(13, "[b]not markup[/b] && echo hi", "R0", 0.9, 8))
	var markup_txt: String = view._cards_label.get_parsed_text()
	_check(markup_txt.contains("[b]not markup[/b]"),
		"a command containing bbcode renders as literal text, not markup")

	# -- BIBLE 16: hidden means no work ----------------------------------------
	var t0: float = view._events_timer
	view.visible = false
	view._process(5.0)
	_check(view._events_timer == t0 and not view._events_busy,
		"hidden: the timer does not advance and no poll fires")

	_check(mode_label.text.contains("MODE: LIVE"),
		"mode is still LIVE after data lands (the law)")

	# -- the dock: four-way mutual exclusion -----------------------------------
	var dock = DOCK_SCRIPT.new()
	dock.name = "DockSmoke"
	root.add_child(dock)
	if dock._objective_edit == null:
		dock._ready()   # _ready does not fire for a tree that quits in _initialize
	_check(dock._approvals_btn != null and dock._approvals_btn.toggle_mode,
		"dock has an APPROVALS toggle button in the row")
	dock._approvals_btn.button_pressed = true
	_check(dock._approvals_view != null and dock._approvals_view.visible,
		"toggling APPROVALS opens the authority centre over the dock")
	dock._chronicle_btn.button_pressed = true
	_check(dock._chronicle_view.visible and not dock._approvals_view.visible
		and not dock._approvals_btn.button_pressed,
		"toggling CHRONICLE hides APPROVALS")
	dock._overview_btn.button_pressed = true
	_check(dock._overview_view.visible and not dock._chronicle_view.visible
		and not dock._approvals_view.visible,
		"toggling OVERVIEW hides CHRONICLE and APPROVALS")
	dock._nav_btn.button_pressed = true
	_check(dock._nav_view.visible and not dock._overview_view.visible
		and not dock._approvals_view.visible,
		"toggling NAV hides OVERVIEW and APPROVALS")
	dock._approvals_btn.button_pressed = true
	_check(dock._approvals_view.visible and not dock._nav_view.visible
		and not dock._chronicle_view.visible and not dock._overview_view.visible,
		"toggling APPROVALS hides NAV / CHRONICLE / OVERVIEW (four-way exclusion)")

	print("APPROVALS %s" % ("PASS" if _fails == 0 else "FAIL"))
	return 1 if _fails > 0 else 0


## The authority law, checked in source — with ONE relaxation: this is the
## deck's only screen allowed to POST, and only /approval.
func _check_authority_law() -> void:
	var fa := FileAccess.open(VIEW_PATH, FileAccess.READ)
	if fa == null:
		_check(false, "cannot read %s" % VIEW_PATH)
		return
	var src := fa.get_as_text()
	for banned in ["/propose", "/objective", "/apply", "/push"]:
		_check(not src.contains(banned), "authority law: never posts \"%s\"" % banned)
	var post_lines := 0
	for ln in src.split("\n"):
		if ln.contains("_post(\"/"):
			post_lines += 1
			_check(ln.contains("/approval"),
				"the single transport call targets /approval")
	_check(post_lines == 1, "exactly one POST path in the source (the one relaxation)")
	_check(src.count("METHOD_POST") == 1, "exactly one POST transport in the source")


# ------------------------------------------------------------------ payloads
# The exact shapes GET /events returns (server.py): {"events": [...],
# "last": n, "pending": {id, round, command, tier, p} or {}}.

func _arm_payload(id: int, cmd: String, tier: String, p: float, rnd: int) -> Dictionary:
	return {"events": [{"id": id, "ts": 1000.0 + id, "type": "approval_request",
		"round": rnd, "command": cmd, "tier": tier, "p": p}],
		"last": id,
		"pending": {"id": id, "round": rnd, "command": cmd,
		"tier": tier, "p": p}}


func _confirm_payload(id: int, approved: bool) -> Dictionary:
	return {"events": [{"id": id, "ts": 2000.0 + id, "type": "approval",
		"approved": approved, "command": "curl example.com", "round": 4}],
		"last": id + 100, "pending": {}}


func _stale_payload() -> Dictionary:
	return {"events": [
		{"id": 5, "ts": 1005.0, "type": "approval_request", "round": 2,
			"command": "echo old", "tier": "R0", "p": 0.91},
		{"id": 9, "ts": 1009.0, "type": "approval_request", "round": 7,
			"command": "curl example.org", "tier": "R1", "p": 0.9},
	], "last": 9, "pending": {"id": 9, "round": 7,
		"command": "curl example.org", "tier": "R1", "p": 0.9}}


func _json_bytes(obj: Dictionary) -> PackedByteArray:
	return JSON.stringify(obj).to_utf8_buffer()
