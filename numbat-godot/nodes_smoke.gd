extends SceneTree
## NODES headless smoke — SPEC-35 §3.2 screen G, verified without a seam.
##   godot --headless --path <project> --script res://nodes_smoke.gd
##
## Runs on the FIXTURE INVENTORY: the smoke reads tests/nodes_fixture.json
## (the SPEC-36 §3.1 §3.4 projection), shapes the exact payload GET /nodes
## returns, and feeds it through the view's payload door — no server, no real
## hardware beyond two read-only sanity reads (OS.get_processor_count /
## OS.get_memory_info). Checks: the LIVE law (cyan header, never amber REPLAY
## or blue PROJECTION), one pooled card per machine, utilisation as text +
## DRAWN meters (BIBLE 13), unreachable hosts grey with the reason and NO
## meters at all (no numbers without a source), declarations always cited
## "declared (SPEC-36)" and never mistaken for measurement, the honest empty
## and error states, render stability across a re-poll, polling that stops
## while hidden (BIBLE 16), and Rog's live local row sanity-checked against
## system truth with loose bounds. Plus the dock: NODES opens from the toggle
## row and is mutually exclusive with the other four screens (five-way).
## Prints NODES PASS (exit 0) / NODES FAIL (exit 1).

const VIEW_SCRIPT := preload("res://addons/numbat/nodes_view.gd")
const VIEW_PATH := "res://addons/numbat/nodes_view.gd"
const DOCK_SCRIPT := preload("res://addons/numbat/numbat_dock.gd")
const FIXTURE_PATH := "res://tests/nodes_fixture.json"

const GIB := 1073741824.0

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
	print("NODES smoke")
	_check_read_only_law()

	var view = VIEW_SCRIPT.new()
	view.name = "NodesSmoke"
	root.add_child(view)
	view._build_ui()   # _ready does not fire for a tree that quits in _initialize

	var mode_label: Label = view.find_child("ModeLabel", true, false)
	_check(mode_label != null and view._cards_box != null and view._message != null,
		"view built header / cards / message")
	_check(mode_label.text.contains("MODE: LIVE"), "mode header says MODE: LIVE")
	_check(mode_label.get_theme_color("font_color") == Color("#38d6d0"),
		"mode header is cyan (the LIVE look)")
	_check(mode_label.get_theme_color("font_color") != Color("#f3b65b")
		and mode_label.get_theme_color("font_color") != Color("#648db7"),
		"mode header is neither amber REPLAY nor blue PROJECTION")

	# -- the fixture door: one card per declared machine ----------------------
	var fixture := _read_fixture()
	_check(not fixture.is_empty(), "tests/nodes_fixture.json reads (the declared inventory)")
	view.apply_nodes_payload(_nodes_payload(fixture, _canned_telemetry()))
	_check(view._cards.size() == 4, "one card per machine (rog local + 3 declared remotes)")

	var rog: Dictionary = view._cards.get("rog", {})
	_check(not rog.is_empty() and (rog["panel"] as Control).name == "CardRog",
		"the local machine renders as its declared name (rog)")
	var badge: Label = rog.get("badge", null)
	_check(badge.text == "LIVE" and badge.get_theme_color("font_color") == Color("#38d6d0"),
		"the live machine's badge is the word LIVE in cyan (word + colour, BIBLE 17)")
	var rog_body: RichTextLabel = rog.get("body", null)
	_check(rog_body != null and rog_body.get_parsed_text().contains("16 cores"),
		"the live card renders CPU count")
	_check(rog_body.get_parsed_text().contains("load 12.5%"),
		"the live card renders CPU load as text")
	_check(rog_body.get_parsed_text().contains("32.0 GiB total"),
		"the live card renders RAM total")
	_check(rog_body.get_parsed_text().contains("40% free"),
		"the live card renders disk free as text")
	_check(rog_body.get_parsed_text().contains("not probed"),
		"GPU + VRAM honestly say 'not probed' — v1 cannot see VRAM, never 0%")
	_check(rog_body.get_parsed_text().contains("declared (SPEC-36)"),
		"the declared inventory is cited 'declared (SPEC-36)', never as measurement")
	_check(rog_body.get_parsed_text().contains("d1-rog (decider R0)"),
		"declared organs render with kind + tier")

	# -- BIBLE 13: utilisation is DRAWN, and the draw carries the value -------
	var meters: Dictionary = rog.get("meters", {})
	_check(meters.has("cpu") and meters.has("ram") and meters.has("disk"),
		"the live card owns three drawn meters (CPU / RAM / DISK)")
	_check(is_equal_approx((meters["cpu"] as Control).get("fraction"), 0.125),
		"the CPU meter's fill is the load fraction (12.5% -> 0.125, drawn not pictured)")
	_check(is_equal_approx((meters["ram"] as Control).get("fraction"), 0.6),
		"the RAM meter's fill is the used fraction (60%)")
	_check(is_equal_approx((meters["disk"] as Control).get("fraction"), 0.4),
		"the DISK meter's fill is the FREE fraction (40%)")

	# -- unreachable: grey with the reason, and NO meters ---------------------
	var lappy: Dictionary = view._cards.get("lappy", {})
	_check(not lappy.is_empty(), "lappy renders (declared remote)")
	var lbadge: Label = lappy.get("badge", null)
	_check(lbadge.text == "UNREACHABLE"
		and lbadge.get_theme_color("font_color") == Color("#8394a2"),
		"unreachable hosts are the word UNREACHABLE in grey (BIBLE 5: grey = inactive)")
	var lbody: RichTextLabel = lappy.get("body", null)
	_check(lbody != null and lbody.get_parsed_text().contains("owner-gated"),
		"the unreachable card carries the reason (owner-gated, SPEC-35 §5.2)")
	_check(lbody.get_parsed_text().contains("no telemetry — nothing measured here"),
		"the unreachable card admits it measured nothing")
	_check(not lbody.get_parsed_text().contains("%"),
		"the unreachable card invents no percentages (no zeros that look like facts)")
	_check(not (lappy.get("meters", {}) as Dictionary).has("cpu"),
		"the unreachable card owns NO meters (a drawn bar with no data would lie)")
	_check(lbody.get_parsed_text().contains("declared (SPEC-36)")
		and lbody.get_parsed_text().contains("llama-lappy (decider R0)"),
		"lappy's declared model server renders, cited as a declaration")
	var pi_cap: Label = view._cards.get("pi", {}).get("capacity", null)
	_check(pi_cap != null and pi_cap.text.contains("offline"),
		"pi renders its declared offline capacity class")
	var ryan_body: RichTextLabel = view._cards.get("ryan", {}).get("body", null)
	_check(ryan_body != null and ryan_body.get_parsed_text().contains("no telemetry"),
		"ryan renders unreachable with no invented runs (its organ list is empty)")

	# -- the pool law: a re-poll updates in place, never rebuilds --------------
	var cards_before: int = view._cards_box.get_child_count()
	var rog_body_before: String = rog_body.get_parsed_text()
	view.apply_nodes_payload(_nodes_payload(fixture, _canned_telemetry()))
	_check(view._cards_box.get_child_count() == cards_before and view._cards.size() == 4,
		"a re-poll does not duplicate or rebuild cards (pooled, BIBLE 16)")
	_check(rog_body.get_parsed_text() == rog_body_before,
		"the same payload renders byte-identical text (render stability)")

	# -- an inventory change drops the machine's card --------------------------
	var partial := _nodes_payload(fixture, _canned_telemetry())
	partial["hosts"] = [partial["hosts"][0]]   # lappy only
	view.apply_nodes_payload(partial)
	_check(view._cards.size() == 2 and not view._cards.has("pi"),
		"a machine the inventory drops loses its card")

	# -- the honest empty state ------------------------------------------------
	view.apply_nodes_payload({})
	_check(view._message.visible
		and view._message.get_parsed_text().contains("no machine inventory")
		and view._message.get_parsed_text().contains("nothing invented here"),
		"an empty payload renders the honest empty state, not zeros")

	# -- fail-open display -----------------------------------------------------
	view.apply_nodes_payload({"error": "nodes report failed: RuntimeError: simulated"})
	_check(view._message.visible
		and view._message.get_parsed_text().contains("nodes unavailable"),
		"an error payload renders as text ('nodes unavailable'), never a crash")

	# -- THE LIVE SANITY: Rog's local row vs system truth, loose bounds --------
	var truth_count := OS.get_processor_count()
	var mem: Dictionary = OS.get_memory_info()
	var truth_total := int(mem.get("physical", 0))
	_check(truth_count >= 1 and truth_count <= 4096,
		"system truth: CPU count in loose bounds (%d cores)" % truth_count)
	_check(truth_total >= GIB and truth_total <= 1024.0 * GIB,
		"system truth: physical RAM in loose bounds (%s)" % _bytes(truth_total))
	var live_tel := {"cpu": {"count": truth_count, "load_pct": 3.0, "load_note": ""},
		"ram": {"total_bytes": truth_total, "used_bytes": int(truth_total / 2),
			"free_bytes": truth_total - int(truth_total / 2), "used_pct": 50.0},
		"disks": [{"path": "C:/", "total_bytes": 100.0 * GIB, "free_bytes": 40.0 * GIB,
			"free_pct": 40.0}],
		"gpu": {"probed": false, "reason": "v1 is local-only"}, "notes": []}
	view.apply_nodes_payload(_nodes_payload(fixture, live_tel))
	var live_body: RichTextLabel = view._cards.get("rog", {}).get("body", null)
	_check(live_body != null and live_body.get_parsed_text().contains("%d cores" % truth_count),
		"the live local row renders the machine's REAL core count (%d)" % truth_count)
	_check(live_body != null
		and live_body.get_parsed_text().contains(_bytes(truth_total) + " total"),
		"the live local row renders the machine's REAL physical RAM (%s)" % _bytes(truth_total))
	_check(live_body != null and live_body.get_parsed_text().contains("load 3%"),
		"the live local row renders a real load figure (loose: any 0..100 value)")
	_check((view._cards.get("rog", {}).get("badge", null) as Label) != null
		and (view._cards["rog"]["badge"] as Label).text == "LIVE",
		"the live sanity row still badges LIVE (truth, not declaration)")

	_check(mode_label.text.contains("MODE: LIVE"),
		"mode is still LIVE after data lands (the law)")

	# -- BIBLE 16: hidden means no work ----------------------------------------
	var t0: float = view._nodes_timer
	view.visible = false
	view._process(5.0)
	_check(view._nodes_timer == t0 and not view._nodes_busy,
		"hidden: the timer does not advance and no poll fires")

	# -- the dock: five-way mutual exclusion -----------------------------------
	var dock = DOCK_SCRIPT.new()
	dock.name = "DockSmoke"
	root.add_child(dock)
	if dock._objective_edit == null:
		dock._ready()   # _ready does not fire for a tree that quits in _initialize
	_check(dock._nodes_btn != null and dock._nodes_btn.toggle_mode,
		"dock has a NODES toggle button in the row")
	dock._nodes_btn.button_pressed = true
	_check(dock._nodes_view != null and dock._nodes_view.visible,
		"toggling NODES opens the machine inventory over the dock")
	dock._chronicle_btn.button_pressed = true
	_check(dock._chronicle_view.visible and _hidden(dock._nodes_view)
		and _hidden(dock._approvals_view),
		"toggling CHRONICLE hides NODES (five-way exclusion)")
	dock._overview_btn.button_pressed = true
	_check(dock._overview_view.visible and _hidden(dock._chronicle_view)
		and _hidden(dock._nodes_view),
		"toggling OVERVIEW hides CHRONICLE and NODES")
	dock._nav_btn.button_pressed = true
	_check(dock._nav_view.visible and _hidden(dock._overview_view)
		and _hidden(dock._nodes_view),
		"toggling NAV hides OVERVIEW and NODES")
	dock._approvals_btn.button_pressed = true
	_check(dock._approvals_view.visible and _hidden(dock._nav_view)
		and _hidden(dock._nodes_view),
		"toggling APPROVALS hides NAV and NODES")
	dock._nodes_btn.button_pressed = true
	_check(dock._nodes_view.visible and _hidden(dock._approvals_view)
		and _hidden(dock._nav_view) and _hidden(dock._chronicle_view)
		and _hidden(dock._overview_view),
		"toggling NODES hides APPROVALS / NAV / CHRONICLE / OVERVIEW (all five exclusive)")

	var code := 1 if _fails > 0 else 0
	# A headless run never iterates a frame, so queue_free'd cards would leak
	# RIDs into stderr — free the whole harness immediately instead.
	view.free()
	dock.free()
	print("NODES %s" % ("PASS" if _fails == 0 else "FAIL"))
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
# The exact shape GET /nodes returns (server.py nodes_report), built from the
# fixture inventory + canned telemetry — no real hardware is touched.

func _read_fixture() -> Dictionary:
	var fa := FileAccess.open(FIXTURE_PATH, FileAccess.READ)
	if fa == null:
		return {}
	var parsed = JSON.parse_string(fa.get_as_text())
	return parsed if typeof(parsed) == TYPE_DICTIONARY else {}


func _canned_telemetry() -> Dictionary:
	return {"cpu": {"count": 16, "load_pct": 12.5, "load_note": ""},
		"ram": {"total_bytes": 32.0 * GIB, "used_bytes": 19.2 * GIB,
			"free_bytes": 12.8 * GIB, "used_pct": 60.0},
		"disks": [{"path": "C:/", "total_bytes": 476.0 * GIB,
			"free_bytes": 190.4 * GIB, "free_pct": 40.0}],
		"gpu": {"probed": false,
			"reason": "v1 is local-only — GPU/VRAM probes are v2 (owner-gated, SPEC-35 §5.2)"},
		"notes": []}


## Shape the fixture the way server.py nodes_report does: the local host's
## declarations merge into the live row; every other host is declared
## unreachable with its reason.
func _nodes_payload(fixture: Dictionary, telemetry: Dictionary) -> Dictionary:
	var local_decl: Dictionary = {}
	var hosts: Array = []
	var local_name := str(fixture.get("local_host", ""))
	for h in fixture.get("hosts", []):
		if typeof(h) != TYPE_DICTIONARY:
			continue
		if str((h as Dictionary).get("name", "")) == local_name:
			local_decl = h
		else:
			hosts.append({"name": str((h as Dictionary).get("name", "?")),
				"reach": "unreachable",
				"reason": str((h as Dictionary).get("unreachable_reason", "")),
				"capacity": (h as Dictionary).get("capacity", null),
				"organs": (h as Dictionary).get("organs", [])})
	var local := {
		"name": local_name, "reach": "live",
		"capacity": local_decl.get("capacity", null),
		"organs": local_decl.get("organs", []),
		"cpu": telemetry.get("cpu", null), "ram": telemetry.get("ram", null),
		"disks": telemetry.get("disks", []), "gpu": telemetry.get("gpu", {}),
		"notes": telemetry.get("notes", []),
	}
	return {"local": local, "hosts": hosts,
		"fixture": {"path": FIXTURE_PATH, "exists": true, "note": ""},
		"source": "live local telemetry: stdlib ctypes/os/shutil · declared inventory: nodes_fixture.json (SPEC-36 §3.1 §3.4, projected not re-declared)"}


func _bytes(v: int) -> String:
	var f := float(v)
	var units := ["B", "KiB", "MiB", "GiB", "TiB"]
	var i := 0
	while f >= 1024.0 and i < units.size() - 1:
		f /= 1024.0
		i += 1
	return "%s %s" % [String.num(f, 1), units[i]]
