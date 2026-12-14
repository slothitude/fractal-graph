@tool
extends Control
## OVERVIEW — VISION-8 screen A: "the screen you leave open".
##
## The system at a glance, over the seam: the scene's nodes (left), the
## activity counters by event type (centre, big-number stat tiles), the
## recent ledger tail (right) and the live event stream ticker (bottom).
## Code-built, opened from the dock like CHRONICLE.
##
## THE LIVE LAW: OVERVIEW is a LIVE view. Its header is cyan and says
## MODE: LIVE — never the amber REPLAY look, which belongs to CHRONICLE
## alone (BIBLE.md section 15: the modes stay visually unmistakable). The
## view only ever GETs: no POST, no approval, no propose, no scene
## mutation, ever. It renders; the dock acts.
##
## Poll cadence: /events 1s (the dock's reconnect law applies), /state 5s,
## /ledger-events 5s. Polling stops while the view is hidden (BIBLE.md 16:
## stop work for off-screen components).

const SERVER_BASE := "http://127.0.0.1:8123"
const EVENTS_POLL_SEC := 1.0
const STATE_POLL_SEC := 5.0
const LEDGER_POLL_SEC := 5.0
const HTTP_TIMEOUT_SEC := 3.0
const TICKER_MAX := 10          # bottom ticker: last 10 events, newest first
const LEDGER_MAX := 20          # right column: last 20 ledger records
const CMD_MAX := 44
const TYPE_MAX := 12            # distinct event types kept as stat tiles

const COL_BG := "#090d12"       # BIBLE.md 5 — the visual language
const COL_BG2 := "#101820"
const COL_PANEL := "#151f29"
const COL_TEXT := "#e2eaf0"
const COL_DIM := "#8394a2"
const COL_CYAN := "#38d6d0"
const COL_GREEN := "#75d69a"
const COL_AMBER := "#f3b65b"
const COL_RED := "#ed6969"
const COL_BLUE := "#648db7"

var _events_http: HTTPRequest
var _state_http: HTTPRequest
var _ledger_http: HTTPRequest
var _events_busy := false
var _state_busy := false
var _ledger_busy := false
var _events_timer := EVENTS_POLL_SEC
var _state_timer := STATE_POLL_SEC
var _ledger_timer := LEDGER_POLL_SEC

var _last_event_id := 0
var _type_counts: Dictionary = {}
var _events_seen := 0
var _ticker: Array = []
var _node_list: Array = []
var _tree_fallback := ""
var _digest := "-"
var _ledger_records: Array = []
var _ledger_note := ""
var _online := false

var _status_label: Label
var _nodes_label: RichTextLabel
var _activity_caption: Label
var _tiles_grid: GridContainer
var _total_num: Label
var _ledger_label: RichTextLabel
var _ticker_label: RichTextLabel
var _tiles: Dictionary = {}     # event type -> {num: Label}


func _ready() -> void:
	_build_ui()


## Idempotent: safe to call twice (a headless driver calls it directly,
## because a SceneTree script that quits in _initialize never reaches _ready).
func _build_ui() -> void:
	if _tiles_grid != null:
		return
	set_anchors_preset(Control.PRESET_FULL_RECT)
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	size_flags_horizontal = Control.SIZE_EXPAND_FILL

	var bg := ColorRect.new()
	bg.name = "Bg"
	bg.color = Color(COL_BG)
	bg.set_anchors_preset(Control.PRESET_FULL_RECT)
	add_child(bg)

	var vbox := VBoxContainer.new()
	vbox.name = "VBox"
	vbox.set_anchors_preset(Control.PRESET_FULL_RECT)
	vbox.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_theme_constant_override("separation", 8)
	add_child(vbox)

	# -- header ------------------------------------------------------------
	var head := HBoxContainer.new()
	head.name = "Header"
	head.add_theme_constant_override("separation", 12)
	vbox.add_child(head)

	var title := Label.new()
	title.name = "Title"
	title.text = "NUMBAT OS — OVERVIEW"
	title.add_theme_color_override("font_color", Color(COL_TEXT))
	title.add_theme_font_size_override("font_size", 24)
	head.add_child(title)

	var mode := Label.new()
	mode.name = "ModeLabel"
	mode.text = "MODE: LIVE"
	mode.add_theme_color_override("font_color", Color(COL_CYAN))
	mode.add_theme_font_size_override("font_size", 15)
	head.add_child(mode)

	_status_label = Label.new()
	_status_label.name = "StatusLabel"
	_status_label.text = "seam: connecting..."
	_status_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_status_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_status_label.add_theme_color_override("font_color", Color(COL_DIM))
	_status_label.add_theme_font_size_override("font_size", 13)
	head.add_child(_status_label)

	# -- three columns -----------------------------------------------------
	var cols := HBoxContainer.new()
	cols.name = "Columns"
	cols.size_flags_vertical = Control.SIZE_EXPAND_FILL
	cols.add_theme_constant_override("separation", 8)
	vbox.add_child(cols)

	# left: NODES
	var nodes_panel := _mk_panel()
	nodes_panel.name = "NodesPanel"
	nodes_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	nodes_panel.size_flags_stretch_ratio = 1.0
	cols.add_child(nodes_panel)
	var nodes_box := VBoxContainer.new()
	nodes_box.add_theme_constant_override("separation", 4)
	nodes_panel.add_child(nodes_box)
	nodes_box.add_child(_mk_caption("NODES  (scene digest)"))
	_nodes_label = RichTextLabel.new()
	_nodes_label.name = "NodesLabel"
	_nodes_label.bbcode_enabled = true
	_nodes_label.selection_enabled = true
	_nodes_label.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_nodes_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	nodes_box.add_child(_nodes_label)

	# centre: ACTIVITY
	var act_panel := _mk_panel()
	act_panel.name = "ActivityPanel"
	act_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cols.add_child(act_panel)
	var act_box := VBoxContainer.new()
	act_box.add_theme_constant_override("separation", 4)
	act_panel.add_child(act_box)
	act_box.add_child(_mk_caption("ACTIVITY  (events by type)"))
	_activity_caption = _mk_caption("window: since the view opened")
	act_box.add_child(_activity_caption)
	_tiles_grid = GridContainer.new()
	_tiles_grid.name = "Tiles"
	_tiles_grid.columns = 3
	_tiles_grid.add_theme_constant_override("h_separation", 6)
	_tiles_grid.add_theme_constant_override("v_separation", 6)
	_tiles_grid.size_flags_vertical = Control.SIZE_EXPAND_FILL
	act_box.add_child(_tiles_grid)

	# right: RECENT LEDGER
	var led_panel := _mk_panel()
	led_panel.name = "LedgerPanel"
	led_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cols.add_child(led_panel)
	var led_box := VBoxContainer.new()
	led_box.add_theme_constant_override("separation", 4)
	led_panel.add_child(led_box)
	led_box.add_child(_mk_caption("RECENT LEDGER  (tail %d)" % LEDGER_MAX))
	_ledger_label = RichTextLabel.new()
	_ledger_label.name = "LedgerLabel"
	_ledger_label.bbcode_enabled = true
	_ledger_label.selection_enabled = true
	_ledger_label.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_ledger_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	led_box.add_child(_ledger_label)

	# -- bottom ticker -----------------------------------------------------
	var tick_panel := _mk_panel()
	tick_panel.name = "TickerPanel"
	tick_panel.custom_minimum_size = Vector2(0, 108)
	vbox.add_child(tick_panel)
	var tick_box := VBoxContainer.new()
	tick_box.add_theme_constant_override("separation", 4)
	tick_panel.add_child(tick_box)
	tick_box.add_child(_mk_caption("EVENT STREAM  (last %d, newest first)" % TICKER_MAX))
	_ticker_label = RichTextLabel.new()
	_ticker_label.name = "TickerLabel"
	_ticker_label.bbcode_enabled = true
	_ticker_label.selection_enabled = true
	_ticker_label.size_flags_vertical = Control.SIZE_EXPAND_FILL
	tick_box.add_child(_ticker_label)

	_events_http = _mk_http()
	_state_http = _mk_http()
	_ledger_http = _mk_http()
	_events_http.request_completed.connect(_on_events_response)
	_state_http.request_completed.connect(_on_state_response)
	_ledger_http.request_completed.connect(_on_ledger_response)

	visibility_changed.connect(_on_visibility)
	_ensure_tile("events", "events seen")
	_total_num = (_tiles["events"]["num"] as Label)
	_render_nodes()
	_render_ledger()
	_render_ticker()


# ------------------------------------------------------------------- widgets

func _mk_panel() -> PanelContainer:
	var p := PanelContainer.new()
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(COL_PANEL)
	sb.set_corner_radius_all(4)
	sb.set_border_width_all(1)
	sb.border_color = Color(COL_DIM, 0.18)
	sb.content_margin_left = 8
	sb.content_margin_right = 8
	sb.content_margin_top = 6
	sb.content_margin_bottom = 6
	p.add_theme_stylebox_override("panel", sb)
	return p


func _mk_caption(text: String) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_color_override("font_color", Color(COL_DIM))
	l.add_theme_font_size_override("font_size", 12)
	return l


func _mk_http() -> HTTPRequest:
	var h := HTTPRequest.new()
	h.timeout = HTTP_TIMEOUT_SEC
	h.use_threads = true
	add_child(h)
	return h


## One big-number stat tile (BIBLE.md 13): the number is the message, the
## caption only names it. Tiles keep their grid position once created.
func _ensure_tile(key: String, caption: String) -> void:
	if _tiles.has(key):
		return
	var tile := PanelContainer.new()
	tile.name = "Tile" + key.capitalize().replace(" ", "")
	tile.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(COL_BG2)
	sb.set_corner_radius_all(4)
	sb.content_margin_left = 8
	sb.content_margin_right = 8
	sb.content_margin_top = 4
	sb.content_margin_bottom = 4
	sb.border_width_bottom = 2
	sb.border_color = Color(_type_color(key), 0.55)
	tile.add_theme_stylebox_override("panel", sb)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 0)
	tile.add_child(box)
	var num := Label.new()
	num.text = "0"
	num.add_theme_font_size_override("font_size", 30)
	num.add_theme_color_override("font_color", Color(_type_color(key)))
	box.add_child(num)
	var cap := Label.new()
	cap.text = caption
	cap.add_theme_font_size_override("font_size", 11)
	cap.add_theme_color_override("font_color", Color(COL_DIM))
	box.add_child(cap)
	_tiles_grid.add_child(tile)
	_tiles[key] = {"num": num}


# ------------------------------------------------------------------ polling

func _process(delta: float) -> void:
	if not is_visible_in_tree():
		return
	_events_timer += delta
	if _events_timer >= EVENTS_POLL_SEC and not _events_busy:
		_events_timer = 0.0
		_poll_events()
	_state_timer += delta
	if _state_timer >= STATE_POLL_SEC and not _state_busy:
		_state_timer = 0.0
		_poll_state()
	_ledger_timer += delta
	if _ledger_timer >= LEDGER_POLL_SEC and not _ledger_busy:
		_ledger_timer = 0.0
		_poll_ledger()


func _on_visibility() -> void:
	if visible:
		# first frame after (re)showing: poll everything at once
		_events_timer = EVENTS_POLL_SEC
		_state_timer = STATE_POLL_SEC
		_ledger_timer = LEDGER_POLL_SEC


func _poll_events() -> void:
	_events_busy = true
	var err := _events_http.request(SERVER_BASE + "/events?since=" + str(_last_event_id))
	if err != OK:
		_events_busy = false
		_set_online(false, "poll rejected (%d)" % err)


func _on_events_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_events_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_set_online(false, "drop (result=%d code=%d)" % [result, response_code])
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_set_online(false, "bad /events payload")
		return
	_set_online(true, "")
	apply_events_payload(data)


func _poll_state() -> void:
	_state_busy = true
	var err := _state_http.request(SERVER_BASE + "/state")
	if err != OK:
		_state_busy = false
		_set_online(false, "state poll rejected (%d)" % err)


func _on_state_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_state_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) == TYPE_DICTIONARY and str(data.get("type", "")) == "state":
		apply_state_payload(data)


func _poll_ledger() -> void:
	_ledger_busy = true
	var err := _ledger_http.request(
		SERVER_BASE + "/ledger-events?limit=" + str(LEDGER_MAX))
	if err != OK:
		_ledger_busy = false
		_set_online(false, "ledger poll rejected (%d)" % err)


func _on_ledger_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_ledger_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_render_ledger_error("drop (result=%d code=%d)" % [result, response_code])
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_render_ledger_error("bad /ledger-events payload")
		return
	apply_ledger_payload(data)


func _set_online(on: bool, note: String) -> void:
	if on == _online and note.is_empty():
		return
	_online = on
	if on:
		_status_label.text = "seam: online · 127.0.0.1:8123"
		_status_label.add_theme_color_override("font_color", Color(COL_CYAN))
	else:
		_status_label.text = "seam: offline — retrying (%s)" % note
		_status_label.add_theme_color_override("font_color", Color(COL_RED))


# ------------------------------------------------------- payloads (doors)

## Feed a /events response straight in (also the headless driver's door).
func apply_events_payload(data: Dictionary) -> void:
	var evs = data.get("events", [])
	if typeof(evs) != TYPE_ARRAY:
		evs = []
	for ev in evs:
		_record_event(ev)
	_last_event_id = int(data.get("last", _last_event_id))
	_render_activity()
	_render_ticker()


## Feed a /state response straight in.
func apply_state_payload(data: Dictionary) -> void:
	var nodes = data.get("node_list", [])
	_node_list = []
	if typeof(nodes) == TYPE_ARRAY:
		for n in nodes:
			if typeof(n) == TYPE_DICTIONARY:
				_node_list.append(n)
	_tree_fallback = str(data.get("tree", ""))
	var dig := str(data.get("digest", "-"))
	if dig != _digest:
		_digest = dig
	_render_nodes()


## Feed a /ledger-events response straight in.
func apply_ledger_payload(data: Dictionary) -> void:
	var recs = data.get("records", [])
	_ledger_records = []
	if typeof(recs) == TYPE_ARRAY:
		for r in recs:
			if typeof(r) == TYPE_DICTIONARY:
				_ledger_records.append(r)
	_ledger_note = str(data.get("note", ""))
	if str(data.get("path", "")) != "":
		_ledger_note = "%s · %s" % [str(data.get("path")), _ledger_note]
	_render_ledger()


# ------------------------------------------------------------------- events

func _record_event(ev) -> void:
	if typeof(ev) != TYPE_DICTIONARY:
		return
	var etype := str(ev.get("type", "?"))
	if etype != "events":
		_type_counts[etype] = int(_type_counts.get(etype, 0)) + 1
		if _tiles.has(etype):
			(_tiles[etype]["num"] as Label).text = str(_type_counts[etype])
		elif _type_counts.size() <= TYPE_MAX:
			_ensure_tile(etype, etype)
			(_tiles[etype]["num"] as Label).text = str(_type_counts[etype])
	_events_seen += 1
	if _total_num != null:
		_total_num.text = str(_events_seen)
	_ticker.push_front(ev.duplicate())
	while _ticker.size() > TICKER_MAX:
		_ticker.pop_back()


# ---------------------------------------------------------------- rendering

func _render_nodes() -> void:
	_nodes_label.clear()
	_nodes_label.append_text("[color=%s]digest %s · %d nodes[/color]\n" % [
		COL_BLUE, _digest, _node_list.size()])
	if _node_list.is_empty():
		if not _tree_fallback.is_empty():
			_nodes_label.append_text("[color=%s]%s[/color]" % [COL_DIM, _tree_fallback])
		else:
			_nodes_label.append_text("[color=%s]waiting for /state ...[/color]" % COL_DIM)
		return
	for n in _node_list:
		var depth := int(n.get("depth", 0))
		var pos = n.get("position", [0.0, 0.0, 0.0])
		var pos_txt := "(?, ?, ?)"
		if typeof(pos) == TYPE_ARRAY and (pos as Array).size() == 3:
			pos_txt = "(%.2f, %.2f, %.2f)" % [
				float(pos[0]), float(pos[1]), float(pos[2])]
		var ntype := str(n.get("type", ""))
		var type_txt := " (%s)" % ntype if not ntype.is_empty() else ""
		_nodes_label.append_text("%s[color=%s]%s[/color][color=%s]%s[/color]  [color=%s]%s[/color]\n" % [
			"    ".repeat(depth), COL_TEXT, str(n.get("name", "?")),
			COL_BLUE, type_txt, COL_DIM, pos_txt])


func _render_activity() -> void:
	var extra := _type_counts.size() - TYPE_MAX
	if extra > 0:
		_activity_caption.text = "window: since the view opened  (+%d more types)" % extra
	else:
		_activity_caption.text = "window: since the view opened"


func _render_ledger() -> void:
	_ledger_label.clear()
	if _ledger_note.contains("no ledger yet"):
		_ledger_label.append_text("[color=%s]no ledger yet[/color]" % COL_DIM)
		if not _ledger_note.is_empty():
			_ledger_label.append_text("[color=%s]\n%s[/color]" % [COL_DIM, _ledger_note])
		return
	if _ledger_records.is_empty():
		_ledger_label.append_text("[color=%s]no records in the tail[/color]" % COL_DIM)
		return
	for i in range(_ledger_records.size() - 1, -1, -1):   # newest first
		_ledger_label.append_text(_ledger_line(_ledger_records[i]) + "\n")


func _ledger_line(rec: Dictionary) -> String:
	var dec_v = rec.get("decision", null)
	var dec_s := str(dec_v) if typeof(dec_v) == TYPE_STRING and not str(dec_v).is_empty() else ""
	var h := str(rec.get("hash", ""))
	if dec_s.is_empty():
		return "[color=%s]R%s · round marker[/color]  [color=%s]#%s[/color]" % [
			COL_DIM, str(rec.get("round", "?")), COL_DIM, h]
	return "[color=%s]R%s[/color] [color=%s][b]%s[/b][/color] [color=%s]%s[/color]  [color=%s]#%s[/color]" % [
		COL_DIM, str(rec.get("round", "?")), _decision_color(dec_s),
		dec_s.to_upper(), COL_TEXT, _clip(str(rec.get("command", ""))),
		COL_DIM, h]


func _render_ticker() -> void:
	_ticker_label.clear()
	if _ticker.is_empty():
		_ticker_label.append_text("[color=%s]no events yet[/color]" % COL_DIM)
		return
	for ev in _ticker:
		_ticker_label.append_text(_ticker_line(ev) + "\n")


func _ticker_line(ev: Dictionary) -> String:
	var etype := str(ev.get("type", "?"))
	var ts := float(ev.get("ts", 0.0))
	var head := "[color=%s]%s[/color] [color=%s][b]%s[/b][/color]" % [
		COL_DIM, _fmt_clock(ts), _type_color(etype), etype.to_upper()]
	match etype:
		"decision":
			return "%s [color=%s]R%s %s[/color] p=%s [color=%s]%s[/color]" % [
				head, _decision_color(str(ev.get("decision", ""))),
				str(ev.get("round", "?")), str(ev.get("decision", "?")).to_upper(),
				str(ev.get("p", "?")), COL_TEXT, _clip(str(ev.get("command", "")))]
		"approval_request":
			return "%s [color=%s]PENDING id=%s tier=%s p=%s[/color] [color=%s]%s[/color]" % [
				head, COL_AMBER, str(ev.get("id", "?")), str(ev.get("tier", "?")),
				str(ev.get("p", "?")), COL_TEXT, _clip(str(ev.get("command", "")))]
		"approval":
			return "%s [color=%s]id=%s %s[/color] [color=%s]%s[/color]" % [
				head, COL_GREEN, str(ev.get("id", "?")),
				"approved" if ev.get("approved", false) else "DENIED",
				COL_TEXT, _clip(str(ev.get("command", "")))]
		"applied":
			return "%s [color=%s]digest %s — reload demo/demo.tscn[/color]" % [
				head, COL_GREEN, str(ev.get("digest", "?"))]
		"objective":
			return "%s [color=%s]%s[/color]" % [head, COL_TEXT,
				_clip(str(ev.get("goal", "")))]
		_:
			return "%s" % head


func _render_ledger_error(note: String) -> void:
	_ledger_label.clear()
	_ledger_label.append_text("[color=%s]ledger unavailable — %s[/color]" % [COL_DIM, note])


# ------------------------------------------------------------------ helpers

func _type_color(t: String) -> String:
	match t:
		"decision", "events":   # "events" = the total tile; server types never collide
			return COL_CYAN
		"approval_request":
			return COL_AMBER
		"approval", "applied":
			return COL_GREEN
		"objective":
			return COL_BLUE
		_:
			return COL_DIM


func _decision_color(dec: String) -> String:
	var d := dec.to_lower()
	if d.begins_with("allow"):
		return COL_GREEN
	if d.begins_with("deny") or d.begins_with("refus") or d == "error":
		return COL_RED
	if d.begins_with("escalate"):
		return COL_AMBER
	if d == "shadow":
		return COL_BLUE
	return COL_DIM


func _fmt_clock(t: float) -> String:
	var d := Time.get_datetime_dict_from_unix_time(int(t))
	return "%02d:%02d:%02d" % [d.hour, d.minute, d.second]


func _clip(s: String) -> String:
	if s.length() > CMD_MAX:
		return s.substr(0, CMD_MAX - 3) + "..."
	return s
