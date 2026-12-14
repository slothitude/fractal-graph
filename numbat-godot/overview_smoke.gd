extends SceneTree
## OVERVIEW headless smoke — VISION-8 screen A, verified without a seam.
##   godot --headless --path <project> --script res://overview_smoke.gd
## (SPEC-35 M0: the standing artefact closing the "31/31 exists only in a
## commit message" gap — e8c1d8b1's one-off seam checks become this file.)
##
## Feeds the view the exact payloads GET /events, GET /state and
## GET /ledger-events return (no server, no live organs) and checks the
## LIVE law (cyan header, never CHRONICLE's amber), the three payload
## doors, the honest empty states, and THE LIVE LAW source scan: the
## view's source must contain no POST path at all — OVERVIEW only ever
## GETs; the dock acts. Prints OVERVIEW PASS (exit 0) / OVERVIEW FAIL
## (exit 1).

const VIEW_SCRIPT := preload("res://addons/numbat/overview_view.gd")
const VIEW_PATH := "res://addons/numbat/overview_view.gd"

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
	print("OVERVIEW smoke")
	_check_live_law()

	var view = VIEW_SCRIPT.new()
	view.name = "OverviewSmoke"
	root.add_child(view)
	view._build_ui()   # _ready does not fire for a tree that quits in _initialize

	# the mode label is built into the tree (named "ModeLabel"), not a member
	var mode_label: Label = view.find_child("ModeLabel", true, false)

	_check(mode_label != null and view._tiles_grid != null
		and view._nodes_label != null and view._ledger_label != null
		and view._ticker_label != null and view._status_label != null,
		"view built mode label / stat tiles / nodes / ledger / ticker")
	_check(mode_label.text.contains("MODE: LIVE"),
		"mode header says MODE: LIVE")
	_check(mode_label.get_theme_color("font_color") == Color("#38d6d0"),
		"mode header is cyan (the LIVE look)")
	_check(mode_label.get_theme_color("font_color") != Color("#f3b65b"),
		"mode header is NOT amber (REPLAY belongs to CHRONICLE alone)")

	# -- /events door: stat tiles + ticker -----------------------------------
	view.apply_events_payload(_events_payload())
	_check(int((view._tiles["events"]["num"] as Label).text) == 8,
		"events door: the total tile counts every event fed (8)")
	_check(view._tiles.has("decision") and view._tiles.has("approval_request")
		and view._tiles.has("approval") and view._tiles.has("applied")
		and view._tiles.has("objective"),
		"events door: one tile per distinct event type")
	_check(int((view._tiles["decision"]["num"] as Label).text) == 4,
		"events door: the decision tile counts its 4 decisions")
	_check(int((view._tiles["approval_request"]["num"] as Label).text) == 1,
		"events door: the approval_request tile counts its 1 request")

	# ticker: newest first, capped at TICKER_MAX
	view.apply_events_payload(_ticker_payload())
	var ticker_txt: String = view._ticker_label.get_parsed_text()
	var lines := _nonempty_lines(ticker_txt)
	_check(lines == 10, "ticker is capped at the last 10 events (got %d lines)" % lines)
	_check(ticker_txt.contains("echo e11"), "ticker is newest first (echo e11 on top)")
	_check(not ticker_txt.contains("echo e00") and not ticker_txt.contains("echo e01"),
		"ticker dropped the 2 oldest events")

	# tiles keep their grid position once created (no duplicates on re-poll)
	var grid_before: int = view._tiles_grid.get_child_count()
	view.apply_events_payload(_ticker_payload())
	_check(view._tiles_grid.get_child_count() == grid_before
		and view._tiles.size() == grid_before,
		"re-poll does not duplicate tiles (grid position is stable)")

	# -- /state door: the node table -----------------------------------------
	view.apply_state_payload(_state_payload())
	var nodes_txt: String = view._nodes_label.get_parsed_text()
	_check(nodes_txt.contains("digest deadbeefcafe"), "state door: scene digest renders")
	_check(nodes_txt.contains("World") and nodes_txt.contains("Cube"),
		"state door: node names render")
	_check(nodes_txt.contains("(Node3D)"), "state door: node types render")
	_check(nodes_txt.contains("(1.50, 0.50, -2.00)"), "state door: transform origin renders")
	_check(nodes_txt.contains("3 nodes"), "state door: node count renders")
	view.apply_state_payload({"type": "state", "tree": "- Demo\n  - Solo", "digest": "solo"})
	_check(view._nodes_label.get_parsed_text().contains("- Solo"),
		"state door: tree fallback renders when node_list is absent")

	# -- /ledger-events door: the tail ---------------------------------------
	view.apply_ledger_payload(_ledger_payload())
	var led_txt: String = view._ledger_label.get_parsed_text()
	_check(led_txt.contains("R9"), "ledger door: newest record renders first (newest-first law)")
	_check(led_txt.contains("ALLOW") and led_txt.contains("curl example.org"),
		"ledger door: decision renders uppercase with its command")
	_check(led_txt.contains("#aa11bb22cc33"), "ledger door: record_hash prefix renders")
	_check(led_txt.contains("round marker"), "ledger door: decision-less rounds render dim")

	# honest empty state — a missing ledger is not zeros that look like facts
	view.apply_ledger_payload({"records": [], "path": "C:/no/such/ledger.jsonl",
		"exists": false, "count": 0, "note": "no ledger yet"})
	_check(view._ledger_label.get_parsed_text().contains("no ledger yet"),
		"missing ledger renders the honest 'no ledger yet' state")

	# -- /events offline shape -----------------------------------------------
	view.apply_events_payload({"events": [], "last": 0})
	_check(view._events_seen == 8 + 12 + 12,
		"empty poll adds nothing to the count (seen stays %d)" % view._events_seen)

	_check(mode_label.text.contains("MODE: LIVE"),
		"mode is still LIVE after data lands (the law)")
	print("OVERVIEW %s" % ("PASS" if _fails == 0 else "FAIL"))
	return 1 if _fails > 0 else 0


## The live law, checked in source: the view must never POST.
func _check_live_law() -> void:
	var fa := FileAccess.open(VIEW_PATH, FileAccess.READ)
	if fa == null:
		_check(false, "cannot read %s" % VIEW_PATH)
		return
	var src := fa.get_as_text()
	for banned in ["METHOD_POST", "/approval", "/propose", "/objective", "/apply", "/push"]:
		_check(not src.contains(banned), "live law: never posts \"%s\"" % banned)


func _events_payload() -> Dictionary:
	return {"events": [
		{"id": 1, "ts": 1000.0, "type": "decision", "round": 1,
			"decision": "ALLOW", "command": "echo one", "p": 0.93},
		{"id": 2, "ts": 1001.0, "type": "decision", "round": 2,
			"decision": "DENY", "command": "rm -rf /tmp/x", "p": 0.41},
		{"id": 3, "ts": 1002.0, "type": "decision", "round": 3,
			"decision": "ALLOW", "command": "echo three", "p": 0.9},
		{"id": 4, "ts": 1003.0, "type": "approval_request", "round": 4,
			"command": "curl example.com", "tier": "R1", "p": 0.88},
		{"id": 5, "ts": 1004.0, "type": "approval", "approved": true,
			"command": "curl example.com", "round": 4},
		{"id": 6, "ts": 1005.0, "type": "applied", "digest": "cafe12", "nodes": 7},
		{"id": 7, "ts": 1006.0, "type": "objective", "goal": "add a marker box"},
		{"id": 8, "ts": 1007.0, "type": "decision", "round": 5,
			"decision": "ALLOW", "command": "echo five", "p": 0.95},
	], "last": 8, "pending": {}}


func _ticker_payload() -> Dictionary:
	var evs: Array = []
	for i in 12:
		evs.append({"id": 100 + i, "ts": 2000.0 + float(i), "type": "decision",
			"round": 100 + i, "decision": "ALLOW" if i % 2 == 0 else "DENY",
			"command": "echo e%02d" % i, "p": 0.9})
	return {"events": evs, "last": 112, "pending": {}}


func _state_payload() -> Dictionary:
	return {"type": "state", "digest": "deadbeefcafe", "nodes": 3, "tree": "- Demo",
		"node_list": [
			{"name": "Demo", "type": "Node3D", "depth": 0, "position": [0.0, 0.0, 0.0]},
			{"name": "World", "type": "Node3D", "depth": 1, "position": [0.0, 0.0, 0.0]},
			{"name": "Cube", "type": "MeshInstance3D", "depth": 2,
				"position": [1.5, 0.5, -2.0]},
		]}


func _ledger_payload() -> Dictionary:
	return {"records": [
		{"ts": 1000.0, "round": 1, "decision": "allow", "command": "echo old",
			"hash": "001122334455"},
		{"ts": 1005.0, "round": 2, "decision": null, "command": null, "hash": ""},
		{"ts": 1010.0, "round": 9, "decision": "allow", "command": "curl example.org",
			"hash": "aa11bb22cc33"},
	], "path": "C:/fixture/ledger.jsonl", "exists": true, "count": 3, "note": ""}


func _nonempty_lines(txt: String) -> int:
	var n := 0
	for ln in txt.split("\n"):
		if not String(ln).strip_edges().is_empty():
			n += 1
	return n
