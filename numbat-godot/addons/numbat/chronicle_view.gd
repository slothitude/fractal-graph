@tool
extends Control
## CHRONICLE — the time-replay view (the deck's TIME environment seed).
##
## It reads the harness ledger through the seam (GET /chronicle) and shows a
## chosen moment: a scrubber across the event span, the events around the
## scrub position (5 before / 5 after), and the "STATE AT t" reconstruction
## (counts by decision + the last command per round, up to that moment).
##
## THE REPLAY LAW: CHRONICLE is ALWAYS replay. It only ever GETs — no POST,
## no approval, no propose, no scene mutation, ever. BIBLE.md section 15
## makes live / replay / simulation visually unmistakable: this view's amber
## header says REPLAY in plain text and colour. Simulation lives elsewhere;
## live is the dock this view covers.

const SERVER_BASE := "http://127.0.0.1:8123"
const SPAN_POLL_SEC := 30.0        # a ledger replay: slow re-poll is enough
const HTTP_TIMEOUT_SEC := 5.0
const WINDOW_RADIUS := 5           # 5 events before / 5 after the scrub
const STATE_ROUND_MAX := 8         # per-round lines kept in STATE AT t
const CMD_MAX := 56

const COL_AMBER := "#f3b65b"       # warning amber = REPLAY, unmistakable
const COL_ALLOW := "#75d69a"
const COL_DENY := "#ed6969"
const COL_ESCALATE := "#f3b65b"
const COL_INFO := "#648db7"
const COL_DIM := "#8394a2"
const COL_TEXT := "#e2eaf0"

var _span_http: HTTPRequest
var _recon_http: HTTPRequest
var _span_busy := false
var _recon_busy := false
var _span_timer := SPAN_POLL_SEC
var _recon_dirty := false
var _recon_t := 0.0

var _events: Array = []
var _t0 := 0.0
var _t1 := 0.0
var _has_span := false
var _ledger_note := ""

var _mode_label: Label
var _span_label: Label
var _slider: HSlider
var _time_label: Label
var _event_list: RichTextLabel
var _state_panel: RichTextLabel


func _ready() -> void:
	_build_ui()


## Idempotent: safe to call twice (the headless smoke calls it directly,
## because a SceneTree script that quits in _initialize never reaches _ready).
func _build_ui() -> void:
	if _slider != null:
		return
	set_anchors_preset(Control.PRESET_FULL_RECT)
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	size_flags_horizontal = Control.SIZE_EXPAND_FILL

	var bg := ColorRect.new()
	bg.name = "Bg"
	bg.color = Color("#090d12")
	bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	add_child(bg)

	var vbox := VBoxContainer.new()
	vbox.name = "VBox"
	vbox.set_anchors_preset(Control.PRESET_FULL_RECT)
	vbox.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_theme_constant_override("separation", 6)
	add_child(vbox)

	_mode_label = Label.new()
	_mode_label.name = "ModeLabel"
	_mode_label.text = "CHRONICLE  |  MODE: REPLAY  (read-only)"
	_mode_label.add_theme_color_override("font_color", Color(COL_AMBER))
	_mode_label.add_theme_font_size_override("font_size", 15)
	vbox.add_child(_mode_label)

	_span_label = Label.new()
	_span_label.name = "SpanLabel"
	_span_label.add_theme_color_override("font_color", Color(COL_DIM))
	vbox.add_child(_span_label)

	var scrub_caption := Label.new()
	scrub_caption.text = "timeline (0 = span start, 1 = span end)"
	scrub_caption.add_theme_color_override("font_color", Color(COL_DIM))
	vbox.add_child(scrub_caption)

	_slider = HSlider.new()
	_slider.name = "Scrubber"
	_slider.min_value = 0.0
	_slider.max_value = 1.0
	_slider.step = 0.001
	_slider.value = 1.0
	_slider.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_slider.custom_minimum_size = Vector2(0, 20)
	_slider.value_changed.connect(_on_scrub)
	vbox.add_child(_slider)

	_time_label = Label.new()
	_time_label.name = "TimeLabel"
	_time_label.add_theme_color_override("font_color", Color(COL_TEXT))
	vbox.add_child(_time_label)

	var list_caption := Label.new()
	list_caption.text = "events around the scrub (5 before / 5 after)"
	list_caption.add_theme_color_override("font_color", Color(COL_DIM))
	vbox.add_child(list_caption)

	_event_list = RichTextLabel.new()
	_event_list.name = "EventList"
	_event_list.bbcode_enabled = true
	_event_list.selection_enabled = true
	_event_list.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_event_list.custom_minimum_size = Vector2(0, 110)
	vbox.add_child(_event_list)

	var state_caption := Label.new()
	state_caption.text = "STATE AT t  (reconstructed from the ledger)"
	state_caption.add_theme_color_override("font_color", Color(COL_DIM))
	vbox.add_child(state_caption)

	_state_panel = RichTextLabel.new()
	_state_panel.name = "StatePanel"
	_state_panel.bbcode_enabled = true
	_state_panel.selection_enabled = true
	_state_panel.custom_minimum_size = Vector2(0, 90)
	vbox.add_child(_state_panel)

	_span_http = _mk_http()
	_recon_http = _mk_http()
	_span_http.request_completed.connect(_on_span_response)
	_recon_http.request_completed.connect(_on_recon_response)

	visibility_changed.connect(_on_visibility)
	_render_empty()


func _mk_http() -> HTTPRequest:
	var h := HTTPRequest.new()
	h.timeout = HTTP_TIMEOUT_SEC
	h.use_threads = true
	add_child(h)
	return h


func _process(delta: float) -> void:
	if not is_visible_in_tree():
		return
	_span_timer += delta
	if _span_timer >= SPAN_POLL_SEC and not _span_busy:
		_span_timer = 0.0
		_fetch_span()
	if _recon_dirty and not _recon_busy:
		_try_fetch_recon()


func _on_visibility() -> void:
	if visible and not _has_span and not _span_busy:
		_span_timer = SPAN_POLL_SEC
		_fetch_span()


# ------------------------------------------------------------------- seam: GET

func _fetch_span() -> void:
	_span_busy = true
	var err := _span_http.request(SERVER_BASE + "/chronicle")
	if err != OK:
		_span_busy = false
		_show_span_error("poll rejected (%d)" % err)


func _on_span_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_span_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_show_span_error("drop (result=%d code=%d)" % [result, response_code])
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_show_span_error("bad /chronicle payload")
		return
	apply_chronicle_payload(data)


func _on_scrub(frac: float) -> void:
	if not _has_span:
		return
	_scrub_to_fraction(frac)


func _try_fetch_recon() -> void:
	if not _recon_dirty or _recon_busy or not is_visible_in_tree():
		return
	_recon_dirty = false
	_recon_busy = true
	var err := _recon_http.request("%s/chronicle?at_t=%s" % [SERVER_BASE, String.num(_recon_t, 6)])
	if err != OK:
		_recon_busy = false
		_show_state_error("poll rejected (%d)" % err)


func _on_recon_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_recon_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_show_state_error("drop (result=%d code=%d)" % [result, response_code])
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_show_state_error("bad /chronicle payload")
		return
	apply_reconstruct(data)


# ------------------------------------------------------------------- payload

## Feed a /chronicle response straight in (also the headless smoke's door).
func apply_chronicle_payload(data: Dictionary) -> void:
	var evs = data.get("events", [])
	if typeof(evs) != TYPE_ARRAY:
		evs = []
	_events = []
	for ev in evs:
		if typeof(ev) == TYPE_DICTIONARY:
			_events.append(ev)
	_ledger_note = str(data.get("path", "default ledger"))
	var span = data.get("span", null)
	if typeof(span) == TYPE_DICTIONARY and not _events.is_empty():
		_t0 = float((span as Dictionary).get("t0", _event_ts(_events[0])))
		_t1 = float((span as Dictionary).get("t1", _t0))
		_has_span = true
	else:
		_t0 = 0.0
		_t1 = 0.0
		_has_span = false
	if _has_span:
		_slider.editable = true
		_scrub_to_fraction(_slider.value)   # scrub position survives re-polls
	else:
		_render_empty()
	_render_header_span()


## Feed the reconstructed state of a /chronicle response into STATE AT t.
func apply_reconstruct(data: Dictionary) -> void:
	var recon = data.get("reconstructed_at_t", null)
	if typeof(recon) != TYPE_DICTIONARY:
		_show_state_error(str(data.get("error", "no state in payload")))
		return
	_render_state(recon)


# ------------------------------------------------------------------- scrubbing

func _scrub_to_fraction(frac: float) -> void:
	var t := _scrub_t(frac)
	_render_time(t)
	_render_window(t)
	_recon_t = t
	_recon_dirty = true
	_try_fetch_recon()


func _scrub_t(frac: float) -> float:
	if not _has_span:
		return 0.0
	return _t0 + clampf(frac, 0.0, 1.0) * (_t1 - _t0)


## Index of the last event at or before t (0 when the scrub is before them all).
func _window_idx(t: float) -> int:
	var idx := -1
	for i in _events.size():
		if _event_ts(_events[i]) <= t:
			idx = i
		else:
			break
	return maxi(0, idx)


# ------------------------------------------------------------------- rendering

func _render_header_span() -> void:
	if _has_span:
		_span_label.text = "%s  ·  %d events  ·  span %ss" % [
			_ledger_note, _events.size(), String.num(_t1 - _t0, 1)]
	else:
		_span_label.text = _ledger_note


func _render_time(t: float) -> void:
	if not _has_span:
		_time_label.text = "t=--"
		return
	var idx := _window_idx(t)
	_time_label.text = "t=%s  (+%ss from span start)  event %d/%d" % [
		_fmt_ts(t), String.num(t - _t0, 1), idx + 1, _events.size()]


func _render_window(t: float) -> void:
	_event_list.clear()
	if _events.is_empty():
		_event_list.append_text("[color=%s]no events in the ledger[/color]" % COL_DIM)
		return
	var idx := _window_idx(t)
	var start := maxi(0, idx - WINDOW_RADIUS)
	var end := mini(_events.size() - 1, idx + WINDOW_RADIUS)
	for i in range(start, end + 1):
		_event_list.append_text(_event_line(_events[i], i == idx) + "\n")


func _event_line(ev: Dictionary, current: bool) -> String:
	var dec_v = ev.get("decision", null)
	var dec_s := str(dec_v) if typeof(dec_v) == TYPE_STRING else ""
	var rel := String.num(_event_ts(ev) - _t0, 1) if _has_span else "-"
	var line: String
	if dec_s.is_empty():
		line = "[color=%s]+%ss[/color] [color=%s]R%s · round marker[/color]" % [
			COL_DIM, rel, COL_DIM, _round_s(ev)]
	else:
		line = "[color=%s]+%ss[/color] [color=%s]R%s[/color] [color=%s][b]%s[/b][/color] [color=%s]%s[/color]" % [
			COL_DIM, rel, COL_DIM, _round_s(ev), _decision_color(dec_s),
			dec_s.to_upper(), COL_TEXT, _clip(str(ev.get("command", "")))]
	if current:
		return "[color=%s][b]>>> [/b][/color]" % COL_AMBER + line
	return "     " + line


func _render_state(recon: Dictionary) -> void:
	_state_panel.clear()
	var cvar = recon.get("counts", {})
	var counts: Dictionary = cvar if typeof(cvar) == TYPE_DICTIONARY else {}
	var parts := PackedStringArray()
	for k in counts.keys():
		parts.append("%s %d" % [str(k), int(counts[k])])
	var counts_txt := "  ·  ".join(parts) if not parts.is_empty() else "no decisions yet"
	_state_panel.append_text("[color=%s][b]STATE AT t=%s[/b][/color]  [color=%s]%s[/color]\n" % [
		COL_AMBER, _fmt_ts(float(recon.get("at_t", 0.0))), COL_TEXT, counts_txt])
	_state_panel.append_text("[color=%s]rounds %s · decisions %s[/color]\n" % [
		COL_DIM, str(recon.get("rounds", 0)), str(recon.get("decisions_total", 0))])
	var lvar = recon.get("last_command_per_round", {})
	var last_by_round: Dictionary = lvar if typeof(lvar) == TYPE_DICTIONARY else {}
	var keys := last_by_round.keys()
	# SPEC-34 M3 (the determinism gate): the render must be byte-stable for
	# ARBITRARY round-id strings. The old `int(a) < int(b)` was not a total
	# order — every non-numeric id collapses to 0 ("abc" vs "xyz" compare
	# equal both ways, an unstable ill-defined order) — so equal keys could
	# render in any order the sorter happens to leave them in. The keys of a
	# dict are unique, so a total order below fixes one permutation.
	keys.sort_custom(func(a, b): return _round_before(str(a), str(b)))
	var start := maxi(0, keys.size() - STATE_ROUND_MAX)
	for i in range(start, keys.size()):
		var entry = last_by_round[keys[i]]
		if typeof(entry) != TYPE_DICTIONARY:
			continue
		var e: Dictionary = entry
		var dec := str(e.get("decision", ""))
		var dec_txt := dec.to_upper() if not dec.is_empty() else "-"
		_state_panel.append_text("[color=%s]R%s[/color] [color=%s]%s[/color] [color=%s]%s[/color]\n" % [
			COL_DIM, str(keys[i]), _decision_color(dec), dec_txt,
			COL_TEXT, _clip(str(e.get("command", "")))])


func _render_empty() -> void:
	_slider.editable = false
	_time_label.text = "t=--"
	_event_list.clear()
	_event_list.append_text("[color=%s]no events in the ledger[/color]" % COL_DIM)
	_state_panel.clear()
	_state_panel.append_text("[color=%s]nothing to reconstruct[/color]" % COL_DIM)


func _show_span_error(note: String) -> void:
	_event_list.clear()
	_event_list.append_text("[color=%s]chronicle unavailable - %s[/color]" % [COL_DIM, note])


func _show_state_error(note: String) -> void:
	_state_panel.clear()
	_state_panel.append_text("[color=%s]state unavailable - %s[/color]" % [COL_DIM, note])


# ------------------------------------------------------------------- helpers

## True when round id a renders before round id b — a TOTAL order over
## arbitrary id strings (SPEC-34 M3): numeric ids first, ascending by value;
## every other id after them, ascending lexicographically; the id itself
## breaks ties ("07" vs "7"). Deterministic, so the same reconstruction
## always renders the same bytes.
func _round_before(a: String, b: String) -> bool:
	var ka := _round_key(a)
	var kb := _round_key(b)
	for i in ka.size():
		if ka[i] < kb[i]:
			return true
		if ka[i] > kb[i]:
			return false
	return false


## Sort key for a round id: [numeric-first, value, id-as-string].
func _round_key(id: String) -> Array:
	if id.is_valid_int():
		return [0, id.to_int(), id]
	return [1, 0, id]


func _decision_color(dec: String) -> String:
	var d := dec.to_lower()
	if d.begins_with("allow") or d == "healed" or d == "healthy":
		return COL_ALLOW
	if d.begins_with("deny") or d.begins_with("refus") or d == "error":
		return COL_DENY
	if d.begins_with("escalate"):
		return COL_ESCALATE
	if d == "shadow":
		return COL_INFO
	return COL_DIM


func _event_ts(ev: Dictionary) -> float:
	return float(ev.get("ts", 0.0))


func _round_s(ev: Dictionary) -> String:
	return str(ev.get("round", "?"))


func _fmt_ts(t: float) -> String:
	return String.num(t, 3)


func _clip(s: String) -> String:
	if s.length() > CMD_MAX:
		return s.substr(0, CMD_MAX - 3) + "..."
	return s
