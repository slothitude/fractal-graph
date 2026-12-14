extends SceneTree
## NAV headless smoke — SPEC-34's JEV-NAV screen, verified without a seam.
##   godot --headless --path <project> --script res://nav_smoke.gd
##
## M1 gate: the view builds on CHRONICLE's scrub doors (it extends
## chronicle_view.gd), the header is blue PROJECTION (never CHRONICLE's
## amber), the /chronicle and /reconstruct payload doors work, the scrubber
## extends into the forecast zone, and the source scan holds: the view's
## source must contain no POST path at all.
## M2 gate: every predicted number renders beside the literal word FORECAST,
## UNCALIBRATED appears at n=0 (no band), and STATE AT t never renders past
## t1 — beyond the ledger the panel refuses and only the forecast speaks.
## M3 gate: the same payload applied twice renders byte-identical text.
## Also checks the dock: NAV opens from the toggle row, mutually exclusive
## with CHRONICLE/OVERVIEW.
## Prints NAV PASS (exit 0) / NAV FAIL (exit 1).

const VIEW_SCRIPT := preload("res://addons/numbat/nav_view.gd")
const VIEW_PATH := "res://addons/numbat/nav_view.gd"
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
	print("NAV smoke")
	_check_projection_law()

	var view = VIEW_SCRIPT.new()
	view.name = "NavSmoke"
	root.add_child(view)
	view._build_ui()   # _ready does not fire for a tree that quits in _initialize

	# the reuse law: NAV is CHRONICLE's scrub doors, extended — not a copy
	var base = (view.get_script() as Script).get_base_script()
	_check(base != null and base.resource_path == "res://addons/numbat/chronicle_view.gd",
		"nav view extends chronicle_view.gd (the scrub doors are CHRONICLE's, inherited)")

	_check(view._mode_label != null and view._slider != null
		and view._event_list != null and view._state_panel != null
		and view._forecast_label != null and view._zone_bar != null,
		"view built scrubber / event list / state panel / FORECAST panel / zone bar")
	_check(view._mode_label.text.contains("NAV"), "mode header says NAV")
	_check(view._mode_label.text.contains("MODE: PROJECTION"),
		"mode header says MODE: PROJECTION")
	_check(view._mode_label.text.contains("forecast ≠ fact"),
		"mode header says forecast ≠ fact (the honesty law, in words)")
	_check(view._mode_label.get_theme_color("font_color") == Color("#648db7"),
		"mode header is muted blue (the PROJECTION look)")
	_check(view._mode_label.get_theme_color("font_color") != Color("#f3b65b"),
		"mode header is NOT amber (REPLAY belongs to CHRONICLE alone)")
	_check(is_equal_approx(view._slider.max_value, 1.2),
		"scrubber extends past 1 into the 20% forecast zone")
	_check(view._zone_bar is Control and view._zone_bar.name == "ZoneBar",
		"the recorded/FORECAST zone bar is drawn (BIBLE 13: draw, don't picture)")
	var caption_truth := false
	for child in view._slider.get_parent().get_children():
		if child is Label and (child as Label).text.contains("FORECAST horizon"):
			caption_truth = true
	_check(caption_truth, "timeline caption says the horizon is display-only")

	# -- the /chronicle door (inherited) --------------------------------------
	view.apply_chronicle_payload(_payload_a())
	_check(view._has_span and view._slider.editable,
		"chronicle door: payload A -> span present, scrubber enabled")
	_check(view._window_idx(1015.0) == 3,
		"inherited scrub maths intact: window index at t=1015 is event 4")
	view._scrub_to_fraction(0.5)
	_check(view._event_list.get_parsed_text().contains("ESCALATE-DENIED")
		and view._event_list.get_parsed_text().contains("curl example.com"),
		"inherited event window renders decisions and commands")

	# -- the STATE AT t door inside the span (fact) ---------------------------
	view.apply_reconstruct(_recon_payload())
	_check(view._state_panel.get_parsed_text().contains("STATE AT t=1015"),
		"reconstruct door inside the span renders STATE AT t (fact, amber-free header aside)")

	# -- the beyond law (M2): past t1 there are no facts ----------------------
	view._scrub_to_fraction(1.2)
	var st: String = view._state_panel.get_parsed_text()
	_check(st.contains("BEYOND THE LEDGER — no facts past this point"),
		"scrub into the forecast zone -> BEYOND THE LEDGER message")
	_check(not st.contains("STATE AT t="),
		"STATE AT t never renders past t1")
	_check(view._time_label.text.contains("FORECAST ZONE"),
		"time label names the FORECAST ZONE past the ledger edge")
	_check(not view._recon_dirty,
		"no state reconstruction is requested past t1")
	# the belt-and-braces door: a payload carrying a future state is refused too
	view.apply_reconstruct(_recon_payload_future())
	_check(view._state_panel.get_parsed_text().contains("BEYOND THE LEDGER"),
		"reconstruct door refuses a payload with at_t beyond t1")
	# facts resume inside the span
	view._scrub_to_fraction(0.5)
	_check(view._recon_dirty,
		"scrubbing back inside the span resumes the reconstruction")

	# -- the /forecast door + the honesty law (M2) ----------------------------
	view.apply_forecast_payload(_forecast_scored())
	var fc: String = view._forecast_label.get_parsed_text()
	_check(fc.contains("v1 linear baseline scaling, seed-blind"),
		"the crude-v1 basis string is part of the render (never hidden)")
	_check(fc.contains("FORECAST makespan ≈ 170 ±15% (n=2 too small)"),
		"predicted makespan carries FORECAST + band + n + the small-n caution")
	_check(fc.contains("FORECAST deadline_misses ≈ 37 ±0% (n=2 too small)"),
		"predicted deadline_misses carries FORECAST + band")
	_check(fc.contains("FORECAST p95_interactive_turnaround ≈ 40 ±12.5% (n=2 too small)"),
		"predicted p95 turnaround carries FORECAST + band")
	_check(fc.contains("FORECAST completed ≈ 100 ±0% (n=2 too small)"),
		"predicted completed carries FORECAST + band")
	_check(fc.contains("--------------------"),
		"predicted numbers sit above a dashed rule")
	_check(fc.contains("calibration: 2 scored forecast(s) · mean MAPE 6.9%"),
		"one calibration sentence with n and mean MAPE")
	_check(fc.contains("scored · MAPE 20%"), "history line shows per-forecast MAPE")
	_check(fc.contains("FORECAST a1a1a1a1"), "history lines carry the forecast id")
	_check(fc.contains("pending · no outcome yet"), "pending history line is honest about it")

	# UNCALIBRATED at n=0 — no band, no fake confidence
	view.apply_forecast_payload(_forecast_uncalibrated())
	fc = view._forecast_label.get_parsed_text()
	_check(fc.contains("UNCALIBRATED"), "n=0 -> the view prints UNCALIBRATED")
	_check(not fc.contains("±"), "n=0 -> no band is drawn")
	_check(fc.contains("FORECAST makespan ≈ 170 (UNCALIBRATED)"),
		"each predicted number still carries FORECAST when uncalibrated")

	# fail-open display: an error payload renders as text, never a crash
	view.apply_forecast_payload({"error": "forecast report failed: ImportError: simulated"})
	_check(view._forecast_label.get_parsed_text().contains("forecast unavailable"),
		"error payload -> 'forecast unavailable', never a crash")

	_check(view._mode_label.text.contains("MODE: PROJECTION"),
		"mode is still PROJECTION after data lands (the law)")

	# -- SPEC-34 M3: the determinism gate -------------------------------------
	# The same payload applied twice must render byte-identical text: a
	# re-poll of a frozen ledger must not move anything under the scrubber.
	view.apply_chronicle_payload(_payload_a())
	var win_first: String = view._event_list.get_parsed_text()
	view.apply_chronicle_payload(_payload_a())
	_check(view._event_list.get_parsed_text() == win_first,
		"the same /chronicle payload applied twice -> identical event-window text")
	view.apply_reconstruct(_recon_payload())
	var state_first: String = view._state_panel.get_parsed_text()
	view.apply_reconstruct(_recon_payload())
	_check(view._state_panel.get_parsed_text() == state_first,
		"the same /chronicle reconstruction applied twice -> identical STATE AT t text")
	view.apply_forecast_payload(_forecast_scored())
	var fc_first: String = view._forecast_label.get_parsed_text()
	view.apply_forecast_payload(_forecast_scored())
	_check(view._forecast_label.get_parsed_text() == fc_first,
		"the same /forecast payload applied twice -> identical FORECAST text")

	# -- the dock: NAV opens from the toggle row, mutually exclusive ----------
	var dock = DOCK_SCRIPT.new()
	dock.name = "DockSmoke"
	root.add_child(dock)
	if dock._objective_edit == null:
		dock._ready()   # _ready does not fire for a tree that quits in _initialize
	_check(dock._nav_btn != null and dock._nav_btn.toggle_mode,
		"dock has a NAV toggle button in the row")
	dock._nav_btn.button_pressed = true
	_check(dock._nav_view != null and dock._nav_view.visible,
		"toggling NAV opens the NAV view over the dock")
	dock._chronicle_btn.button_pressed = true
	_check(dock._chronicle_view != null and dock._chronicle_view.visible
		and not dock._nav_view.visible,
		"toggling CHRONICLE hides NAV (mutual exclusion)")
	dock._overview_btn.button_pressed = true
	_check(dock._overview_view != null and dock._overview_view.visible
		and not dock._chronicle_view.visible,
		"toggling OVERVIEW hides CHRONICLE (mutual exclusion)")
	dock._nav_btn.button_pressed = true
	_check(dock._nav_view.visible and not dock._overview_view.visible,
		"toggling NAV hides OVERVIEW (mutual exclusion)")

	print("NAV %s" % ("PASS" if _fails == 0 else "FAIL"))
	return 1 if _fails > 0 else 0


## The projection law, checked in source: the view must never POST.
func _check_projection_law() -> void:
	var fa := FileAccess.open(VIEW_PATH, FileAccess.READ)
	if fa == null:
		_check(false, "cannot read %s" % VIEW_PATH)
		return
	var src := fa.get_as_text()
	for banned in ["METHOD_POST", "/approval", "/propose", "/objective", "/apply", "/push"]:
		_check(not src.contains(banned), "projection law: never posts \"%s\"" % banned)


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


func _recon_payload() -> Dictionary:
	return {"reconstructed_at_t": {"at_t": 1015.0,
		"counts": {"allow": 3, "deny": 1},
		"decisions_total": 4, "rounds": 4,
		"last_command_per_round": {
			"4": {"command": "echo four", "decision": "deny", "ts": 1015.0}}}}


func _recon_payload_future() -> Dictionary:
	return {"reconstructed_at_t": {"at_t": 1099.0,
		"counts": {"allow": 99}, "decisions_total": 99, "rounds": 9,
		"last_command_per_round": {}}}


func _forecast_scored() -> Dictionary:
	return {
		"path": "tests/forecast_fixture.jsonl", "exists": true,
		"prediction": {"controller": "jev_typed", "seed": 0, "tasks": 100,
			"metrics": {"makespan": 170.0, "deadline_misses": 37.0,
				"p95_interactive_turnaround": 40.0, "completed": 100.0},
			"basis": "v1 linear baseline scaling, seed-blind", "kind": "forecast"},
		"calibration": {"count": 2,
			"per_metric": {"makespan": 15.0, "deadline_misses": 0.0,
				"p95_interactive_turnaround": 12.5, "completed": 0.0},
			"mean_mape": 6.875},
		"history": [
			{"forecast_id": "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1", "created_ts": 1000.0,
				"controller": "jev_typed", "seed": 0, "confidence": 0.9,
				"prediction": {"makespan": 100.0}, "status": "scored",
				"outcome": {"makespan": 120.0},
				"error": {"per_metric": {"makespan": 20.0}, "mean_mape": 20.0,
					"count": 1, "skipped": []}},
			{"forecast_id": "b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2", "created_ts": 2000.0,
				"controller": "traditional", "seed": 1, "confidence": 0.5,
				"prediction": {"makespan": 200.0}, "status": "scored",
				"outcome": {"makespan": 200.0},
				"error": {"per_metric": {"makespan": 0.0}, "mean_mape": 0.0,
					"count": 1, "skipped": []}},
			{"forecast_id": "c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3", "created_ts": 3000.0,
				"controller": "local", "seed": 2, "confidence": 0.75,
				"prediction": {"makespan": 150.0}, "status": "pending",
				"outcome": null, "error": null},
		],
		"pending": 1,
		"replay_digest": "4325ad68d88113798fdc8ee5041fb96b91794e60cbbdcfd963fb3b853734af33",
	}


func _forecast_uncalibrated() -> Dictionary:
	var payload := _forecast_scored()
	payload["calibration"] = {"count": 0, "per_metric": {}, "mean_mape": null}
	return payload
