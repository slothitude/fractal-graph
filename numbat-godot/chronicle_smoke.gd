extends SceneTree
## CHRONICLE headless smoke — the time-replay view, verified without a seam.
##   godot --headless --path <project> --script res://chronicle_smoke.gd
## Feeds the view the exact payloads GET /chronicle returns (no server, no
## live organs) and checks the scrub maths, the 5-before/5-after window, the
## STATE AT t render, the SPEC-34 M3 determinism gate (byte-stable renders
## for arbitrary round-id strings), and THE REPLAY LAW: the view's source
## must contain no POST path at all — CHRONICLE only ever GETs. Prints
## CHRONICLE PASS (exit 0) / CHRONICLE FAIL (exit 1).

const VIEW_SCRIPT := preload("res://addons/numbat/chronicle_view.gd")
const VIEW_PATH := "res://addons/numbat/chronicle_view.gd"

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
	print("CHRONICLE smoke")
	_check_replay_law()

	var view = VIEW_SCRIPT.new()
	view.name = "ChronicleSmoke"
	root.add_child(view)
	view._build_ui()   # _ready does not fire for a tree that quits in _initialize

	_check(view._mode_label != null and view._slider != null
		and view._event_list != null and view._state_panel != null,
		"view built scrubber / event list / state panel")
	_check(view._mode_label.text.contains("REPLAY") and view._mode_label.text.contains("read-only"),
		"mode header says REPLAY (read-only)")
	_check(view._mode_label.get_theme_color("font_color") == Color("#f3b65b"),
		"mode header is amber (unmistakable)")
	_check(view._slider.min_value == 0.0 and view._slider.max_value == 1.0,
		"scrubber maps 0..1 onto the event span")

	# empty ledger -> nothing to span, scrubber parked
	view.apply_chronicle_payload({"events": [], "span": null})
	_check(not view._has_span and not view._slider.editable,
		"empty payload -> no span, scrubber disabled")

	view.apply_chronicle_payload(_payload_a())
	_check(view._has_span and view._slider.editable,
		"payload A -> span present, scrubber enabled")
	_check(view._window_idx(1015.0) == 3,
		"window index at t=1015 is event 4 (last ts <= t)")
	_check(is_equal_approx(view._scrub_t(0.5), 1015.0), "scrub 0.5 -> t=1015")
	view._scrub_to_fraction(0.5)
	_check(view._time_label.text.contains("event 4/7"), "time label shows event 4/7")
	var parsed_a: String = view._event_list.get_parsed_text()
	_check(parsed_a.contains(">>>"), "current event is marked with >>>")
	_check(parsed_a.contains("ESCALATE-DENIED"), "decisions render uppercase")
	_check(parsed_a.contains("curl example.com"), "commands render")
	view._scrub_to_fraction(0.0)
	_check(view._window_idx(view._scrub_t(0.0)) == 0, "scrub 0 -> first event")
	view._scrub_to_fraction(1.0)
	_check(view._window_idx(view._scrub_t(1.0)) == 6, "scrub 1 -> last event")

	# the radius law: exactly 5 before / current / 5 after
	view.apply_chronicle_payload(_payload_b())
	view._scrub_to_fraction(0.5)
	_check(_nonempty_lines(view._event_list.get_parsed_text()) == 2 * 5 + 1,
		"window shows 5 before + current + 5 after (11 lines)")
	_check(view._event_list.get_parsed_text().contains("round marker"),
		"ledger round markers render dim, without a decision")

	# STATE AT t — the reconstruction panel
	view.apply_reconstruct(_recon_payload())
	var st: String = view._state_panel.get_parsed_text()
	_check(st.contains("STATE AT t=1015"), "state panel names the reconstructed moment")
	_check(st.contains("allow 3") and st.contains("deny 1"), "counts by decision up to t")
	_check(st.contains("R2") and st.contains("rm -rf /tmp/x"), "last command per round renders")

	# SPEC-34 M3 — the determinism gate: the render is byte-stable for
	# ARBITRARY round-id strings. The same reconstruction, fed with mixed
	# numeric/non-numeric ids inserted in two different orders, must render
	# byte-identical text: the render may not depend on the key order the
	# payload happened to carry (the old `int(a) < int(b)` collapsed every
	# non-numeric id to 0 and left their relative order undefined).
	view.apply_reconstruct(_recon_mixed_payload(
		["10", "2", "gate-7", "9", "alpha"]))
	var mixed_a: String = view._state_panel.get_parsed_text()
	_check(mixed_a.contains("cmd for 10") and mixed_a.contains("cmd for gate-7"),
		"mixed round ids: numeric and non-numeric ids all render")
	view.apply_reconstruct(_recon_mixed_payload(
		["alpha", "9", "gate-7", "10", "2"]))
	_check(view._state_panel.get_parsed_text() == mixed_a,
		"mixed round ids: two key orders render byte-identical text (determinism)")
	_check(mixed_a.find("cmd for 2") < mixed_a.find("cmd for 9")
		and mixed_a.find("cmd for 9") < mixed_a.find("cmd for 10"),
		"numeric ids order by value (2 before 9 before 10)")
	_check(mixed_a.find("cmd for 10") < mixed_a.find("cmd for alpha")
		and mixed_a.find("cmd for alpha") < mixed_a.find("cmd for gate-7"),
		"non-numeric ids trail the numeric ones, lexicographic (a total order)")
	view.apply_reconstruct(_recon_mixed_payload(
		["10", "2", "gate-7", "9", "alpha"]))
	_check(view._state_panel.get_parsed_text() == mixed_a,
		"the same payload applied twice renders identical text (the M3 render gate)")

	_check(view._mode_label.text.contains("REPLAY"),
		"mode is still REPLAY after data lands (the law)")
	print("CHRONICLE %s" % ("PASS" if _fails == 0 else "FAIL"))
	return 1 if _fails > 0 else 0


## The replay law, checked in source: the view must never POST.
func _check_replay_law() -> void:
	var fa := FileAccess.open(VIEW_PATH, FileAccess.READ)
	if fa == null:
		_check(false, "cannot read %s" % VIEW_PATH)
		return
	var src := fa.get_as_text()
	for banned in ["METHOD_POST", "/approval", "/propose", "/objective", "/apply", "/push"]:
		_check(not src.contains(banned), "replay law: never posts \"%s\"" % banned)


func _payload_a() -> Dictionary:
	var events: Array = []
	var cmds := ["echo one", "rm -rf /tmp/x", "curl example.com", "echo four",
		"echo five", "echo six", "echo seven"]
	var decs := ["allow", "escalate-allowed", "escalate-denied", "deny",
		"allow", "allow", "refused"]
	for i in 7:
		events.append({"ts": 1000.0 + 5.0 * i, "round": i + 1,
			"decision": decs[i], "command": cmds[i], "output_tail": ""})
	return {"events": events, "span": {"t0": 1000.0, "t1": 1030.0, "count": 7},
		"reconstructed_at_t": {"at_t": 1030.0, "counts": {"allow": 3},
		"decisions_total": 3, "rounds": 7, "last_command_per_round": {}}}


func _payload_b() -> Dictionary:
	var events: Array = []
	for i in 20:
		var dec = null if i == 10 else ["allow", "deny", "error", "healed"][i % 4]
		events.append({"ts": 2000.0 + float(i), "round": i + 1, "decision": dec,
			"command": "" if i == 10 else "echo b%d" % i, "output_tail": ""})
	return {"events": events, "span": {"t0": 2000.0, "t1": 2019.0, "count": 20},
		"reconstructed_at_t": null}


func _recon_payload() -> Dictionary:
	return {"reconstructed_at_t": {"at_t": 1015.0,
		"counts": {"allow": 3, "deny": 1, "escalate-allowed": 1},
		"decisions_total": 5, "rounds": 4,
		"last_command_per_round": {
			"1": {"command": "echo one", "decision": "allow", "ts": 1000.0},
			"2": {"command": "rm -rf /tmp/x", "decision": "escalate-allowed", "ts": 1005.0},
			"3": {"command": "curl example.com", "decision": "escalate-denied", "ts": 1010.0},
			"4": {"command": "echo four", "decision": "deny", "ts": 1015.0}}}}


## The same reconstruction, with the round ids inserted in a caller-chosen
## key order — for the M3 byte-stability check (same data, different key
## order, identical render).
func _recon_mixed_payload(key_order: Array) -> Dictionary:
	var rounds := {}
	for k in key_order:
		rounds[str(k)] = {"command": "cmd for %s" % str(k),
			"decision": "allow", "ts": 1015.0}
	return {"reconstructed_at_t": {"at_t": 1015.0,
		"counts": {"allow": key_order.size()},
		"decisions_total": key_order.size(), "rounds": key_order.size(),
		"last_command_per_round": rounds}}


func _nonempty_lines(txt: String) -> int:
	var n := 0
	for ln in txt.split("\n"):
		if not String(ln).strip_edges().is_empty():
			n += 1
	return n
