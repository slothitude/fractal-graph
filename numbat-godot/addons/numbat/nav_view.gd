@tool
extends "res://addons/numbat/chronicle_view.gd"
## NAV — SPEC-34's JEV-NAV screen: the ledger replay joined with the forecast.
##
## It inherits CHRONICLE's scrub doors wholesale (apply_chronicle_payload /
## apply_reconstruct, the 5-before/5-after window, the scrub maths) and adds
## the /forecast overlay: predicted next-episode metrics with MAPE bands,
## one calibration sentence, and the last-5 forecast history. The scrubber
## extends past t1 into a blue FORECAST zone (a display-only horizon, 20% of
## the span) so recorded and projected are separable at a glance.
##
## THE HONESTY LAW (SPEC-34 §3.2): prediction vs fact must be unmissable.
## Every predicted number carries the literal word FORECAST in muted blue
## and sits above a dashed rule; recorded fact keeps the normal palette.
## With no calibration the view prints UNCALIBRATED and draws no band. And
## STATE AT t refuses the future: past t1 the panel reads BEYOND THE LEDGER
## — no facts past this point — because a forecast is never a fact.
##
## THE PROJECTION LAW: NAV's header is muted blue and says MODE: PROJECTION
## — a fourth visual state. Amber REPLAY stays CHRONICLE's alone, cyan LIVE
## stays the live views' (BIBLE.md 15: the modes stay unmistakable). The
## view only ever GETs — read-only, like its parent.

const FORECAST_POLL_SEC := 30.0    # the SPAN_POLL cadence (SPEC-34 §3.3)
const FORECAST_FRAC := 0.2         # forecast zone: 20% of the span, display-only
const TS_EPS := 0.000001
const BAND_MIN_N := 3              # below this the band swings wildly (§7)
const HISTORY_SHOWN := 5           # last-5 forecast lines with per-forecast MAPE
const RULE_DASHES := 56

const COL_PROJECTION := "#648db7"  # muted blue = the deck's shadow/predicted colour

var _forecast_http: HTTPRequest
var _forecast_busy := false
var _forecast_timer := FORECAST_POLL_SEC
var _forecast_data := {}

var _zone_bar: Control
var _forecast_label: RichTextLabel


## Idempotent: builds CHRONICLE's UI first (the inherited doors), then
## re-skins it into NAV — blue PROJECTION header, extended scrubber, forecast
## zone bar and FORECAST panel.
func _build_ui() -> void:
	if _forecast_label != null:
		return
	super._build_ui()

	_mode_label.text = "NAV  |  MODE: PROJECTION  (forecast ≠ fact)"
	_mode_label.add_theme_color_override("font_color", Color(COL_PROJECTION))

	_slider.max_value = 1.0 + FORECAST_FRAC   # 0..1 recorded, 1..1.2 forecast zone
	for child in _slider.get_parent().get_children():
		if child is Label and (child as Label).text.begins_with("timeline ("):
			(child as Label).text = "timeline (0..1 recorded · 1..%.1f FORECAST horizon, display-only)" % (1.0 + FORECAST_FRAC)

	_zone_bar = ZoneBar.new()
	_zone_bar.name = "ZoneBar"
	_zone_bar.custom_minimum_size = Vector2(0, 18)
	_zone_bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_slider.get_parent().add_child(_zone_bar)
	_slider.get_parent().move_child(_zone_bar, _slider.get_index() + 1)

	var fc_caption := Label.new()
	fc_caption.name = "ForecastCaption"
	fc_caption.text = "FORECAST  (the next episode — predicted, never measured)"
	fc_caption.add_theme_color_override("font_color", Color(COL_PROJECTION))
	fc_caption.add_theme_font_size_override("font_size", 12)
	_slider.get_parent().add_child(fc_caption)

	_forecast_label = RichTextLabel.new()
	_forecast_label.name = "ForecastPanel"
	_forecast_label.bbcode_enabled = true
	_forecast_label.selection_enabled = true
	_forecast_label.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_forecast_label.custom_minimum_size = Vector2(0, 110)
	_slider.get_parent().add_child(_forecast_label)

	_forecast_http = _mk_http()
	_forecast_http.request_completed.connect(_on_forecast_response)
	_render_forecast_empty()


## The drawn recorded/forecast zones (BIBLE.md 13: draw, don't picture).
class ZoneBar extends Control:
	func _draw() -> void:
		var w := size.x
		var h := size.y
		if w <= 0.0:
			return
		var recorded_frac := 1.0 / (1.0 + 0.2)
		var fx := w * recorded_frac
		draw_rect(Rect2(0, 0, fx, h), Color("#8394a2"), false, 1.0)
		draw_rect(Rect2(fx, 0, w - fx, h), Color("#648db7"), false, 1.0)
		var x := fx + 3.0
		while x < w - 3.0:
			var x2 := minf(x + 4.0, w - 3.0)
			draw_line(Vector2(x, h * 0.42), Vector2(x2, h * 0.42), Color("#648db7"), 1.0)
			x += 8.0
		var font := ThemeDB.fallback_font
		draw_string(font, Vector2(4, h - 4), "RECORDED",
			HORIZONTAL_ALIGNMENT_LEFT, -1, 10, Color("#8394a2"))
		draw_string(font, Vector2(fx + 4, h - 4), "FORECAST",
			HORIZONTAL_ALIGNMENT_LEFT, -1, 10, Color("#648db7"))


func _process(delta: float) -> void:
	super._process(delta)
	if not is_visible_in_tree():
		return
	_forecast_timer += delta
	if _forecast_timer >= FORECAST_POLL_SEC and not _forecast_busy:
		_forecast_timer = 0.0
		_fetch_forecast()


func _on_visibility() -> void:
	if not is_inside_tree():
		return
	super._on_visibility()
	if visible:
		_forecast_timer = FORECAST_POLL_SEC


# ------------------------------------------------------------------- seam: GET

func _fetch_forecast() -> void:
	_forecast_busy = true
	var err := _forecast_http.request(SERVER_BASE + "/forecast")
	if err != OK:
		_forecast_busy = false
		_show_forecast_error("poll rejected (%d)" % err)


func _on_forecast_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_forecast_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_show_forecast_error("drop (result=%d code=%d)" % [result, response_code])
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_show_forecast_error("bad /forecast payload")
		return
	apply_forecast_payload(data)


# ------------------------------------------------------------------- payload

## Feed a /forecast response straight in (also the headless smoke's door).
func apply_forecast_payload(data: Dictionary) -> void:
	_forecast_data = data
	_render_forecast()


# ------------------------------------------------------------------- scrubbing

## The scrub extends into the forecast zone: past t1 the STATE AT t panel
## refuses — no reconstruction is fetched or rendered beyond the ledger.
func _scrub_to_fraction(frac: float) -> void:
	var t := _scrub_t(frac)
	_render_time(t)
	_render_window(t)
	if _zone_bar != null:
		_zone_bar.queue_redraw()
	if _beyond_ledger(t):
		_recon_dirty = false
		_render_beyond_ledger(t)
		return
	_recon_t = t
	_recon_dirty = true
	_try_fetch_recon()


## The parent clamps to the recorded span; NAV maps the extended 0..1.2 range
## so the forecast zone is scrubbable.
func _scrub_t(frac: float) -> float:
	if not _has_span:
		return 0.0
	return _t0 + clampf(frac, 0.0, 1.0 + FORECAST_FRAC) * (_t1 - _t0)


func _beyond_ledger(t: float) -> bool:
	return _has_span and t > _t1 + TS_EPS


## Belt-and-braces door: even a payload carrying a future reconstruction is
## refused — the STATE AT t panel never renders past t1.
func apply_reconstruct(data: Dictionary) -> void:
	var recon = data.get("reconstructed_at_t", null)
	if typeof(recon) == TYPE_DICTIONARY and _beyond_ledger(float((recon as Dictionary).get("at_t", 0.0))):
		_render_beyond_ledger(float((recon as Dictionary).get("at_t", _t1)))
		return
	super.apply_reconstruct(data)


# ------------------------------------------------------------------- rendering

func _render_time(t: float) -> void:
	if _beyond_ledger(t):
		_time_label.text = "t=%s  (FORECAST ZONE: +%ss past the ledger edge)" % [
			_fmt_ts(t), String.num(t - _t1, 1)]
		_time_label.add_theme_color_override("font_color", Color(COL_PROJECTION))
		return
	_time_label.add_theme_color_override("font_color", Color(COL_TEXT))
	super._render_time(t)


func _render_window(t: float) -> void:
	if not _beyond_ledger(t):
		super._render_window(t)
		return
	# keep the recorded window visible, but mark nothing as "current" — the
	# scrub is in the forecast zone, not on any event
	_event_list.clear()
	if _events.is_empty():
		_event_list.append_text("[color=%s]no events in the ledger[/color]" % COL_DIM)
		return
	var idx := _events.size() - 1
	var start := maxi(0, idx - WINDOW_RADIUS)
	for i in range(start, idx + 1):
		_event_list.append_text(_event_line(_events[i], false) + "\n")


func _render_beyond_ledger(t: float) -> void:
	_state_panel.clear()
	_state_panel.append_text("[color=%s][b]BEYOND THE LEDGER — no facts past this point[/b][/color]\n" % COL_PROJECTION)
	_state_panel.append_text("[color=%s]t=%s is past the last recorded event (t1=%s); only the FORECAST panel speaks here[/color]" % [
		COL_DIM, _fmt_ts(t), _fmt_ts(_t1)])


func _render_forecast() -> void:
	_forecast_label.clear()
	var data := _forecast_data
	if data.has("error"):
		_forecast_label.append_text("[color=%s]forecast unavailable — %s[/color]" % [
			COL_DIM, str(data["error"])])
		return
	var pv = data.get("prediction", null)
	if typeof(pv) != TYPE_DICTIONARY:
		_forecast_label.append_text("[color=%s]bad /forecast payload[/color]" % COL_DIM)
		return
	var pred: Dictionary = pv
	var mv = pred.get("metrics", {})
	var metrics: Dictionary = mv if typeof(mv) == TYPE_DICTIONARY else {}
	var cv = data.get("calibration", {})
	var cal: Dictionary = cv if typeof(cv) == TYPE_DICTIONARY else {}
	var n := int(cal.get("count", 0))
	var pmv = cal.get("per_metric", {})
	var per_metric: Dictionary = pmv if typeof(pmv) == TYPE_DICTIONARY else {}

	_forecast_label.append_text("[color=%s][b]FORECAST (predicted — not measured)[/b][/color]  [color=%s]%s[/color]\n" % [
		COL_PROJECTION, COL_DIM, str(pred.get("basis", ""))])
	for key in metrics.keys():
		_forecast_label.append_text(_metric_line(str(key), float(metrics[key]), n, per_metric) + "\n")
	_forecast_label.append_text("[color=%s]%s[/color]\n" % [COL_PROJECTION, "-".repeat(RULE_DASHES)])

	if n <= 0:
		_forecast_label.append_text("[color=%s][b]UNCALIBRATED[/b][/color][color=%s] — no scored forecasts yet (n=0); bands need recorded outcomes[/color]\n" % [
			COL_PROJECTION, COL_DIM])
	else:
		var mm = cal.get("mean_mape", null)
		var mape_txt := "--" if mm == null else "%s%%" % _fmt_num(float(mm))
		_forecast_label.append_text("[color=%s]calibration: %d scored forecast(s) · mean MAPE %s[/color]\n" % [
			COL_DIM, n, mape_txt])

	var hv = data.get("history", [])
	var hist: Array = hv if typeof(hv) == TYPE_ARRAY else []
	_forecast_label.append_text("[color=%s]recent forecasts (last %d)[/color]\n" % [
		COL_DIM, mini(HISTORY_SHOWN, hist.size())])
	var start := maxi(0, hist.size() - HISTORY_SHOWN)
	for i in range(start, hist.size()):
		if typeof(hist[i]) != TYPE_DICTIONARY:
			continue
		_forecast_label.append_text(_history_line(hist[i] as Dictionary) + "\n")
	_forecast_label.append_text("[color=%s]awaiting outcome: %s forecast(s)[/color]" % [
		COL_DIM, str(data.get("pending", 0))])


## One predicted metric: the literal FORECAST word beside the number (never
## colour-only), a ± band from the per-metric MAPE, UNCALIBRATED at n=0, and
## a visible "too small" word below BAND_MIN_N scored forecasts.
## Bands read the spec's documented shape: `≈40 ±12% (n=7)`.
func _metric_line(key: String, value: float, n: int, per_metric: Dictionary) -> String:
	var line := "[color=%s]FORECAST[/color] [color=%s]%s ≈ %s" % [
		COL_PROJECTION, COL_TEXT, key, _fmt_num(value)]
	if n <= 0:
		return line + " (UNCALIBRATED)[/color]"
	var mv = per_metric.get(key, null)
	if mv == null:
		return line + "[/color]"
	var mape := float(mv)
	var caution := "" if n >= BAND_MIN_N else " too small"
	line += " ±%s%% (n=%d%s)" % [_fmt_num(mape), n, caution]
	return line + "[/color]"


func _history_line(h: Dictionary) -> String:
	var status := str(h.get("status", "?"))
	var state_txt := "pending · no outcome yet"
	if status == "scored":
		var ev = h.get("error", null)
		var mape_txt := "--"
		if typeof(ev) == TYPE_DICTIONARY and (ev as Dictionary).get("mean_mape") != null:
			mape_txt = "%s%%" % _fmt_num(float((ev as Dictionary)["mean_mape"]))
		state_txt = "scored · MAPE %s" % mape_txt
	return "[color=%s]FORECAST %s[/color] [color=%s]%s seed=%s · %s[/color]" % [
		COL_PROJECTION, _clip(str(h.get("forecast_id", "?"))), COL_DIM,
		str(h.get("controller", "?")), str(h.get("seed", "?")), state_txt]


## Trimmed one-decimal number, matching the spec's band shape ("±12", "≈40").
func _fmt_num(v: float) -> String:
	return String.num(v, 1).trim_suffix(".0")


func _render_forecast_empty() -> void:
	if _forecast_label == null:
		return
	_forecast_label.clear()
	_forecast_label.append_text("[color=%s]no forecast yet — waiting for /forecast ...[/color]" % COL_DIM)


func _show_forecast_error(note: String) -> void:
	if _forecast_label == null:
		return
	_forecast_label.clear()
	_forecast_label.append_text("[color=%s]forecast unavailable — %s[/color]" % [COL_DIM, note])
