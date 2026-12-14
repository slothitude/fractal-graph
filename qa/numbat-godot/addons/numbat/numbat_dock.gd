@tool
extends Control
## Numbat dock — the human organ's window onto the decision harness.
## Law: it RENDERS and RELAYS. It never gates, and it never mutates the scene
## live. Scene edits reach this project only through headless batch_edit.gd
## after the suite is green twice; on "applied" the human reloads the scene.
##
## Seam (revised): HTTP long-poll against the Python-owned loopback server.
## GET  /events?since=<id>   -> {"events":[...], "last":n, "pending":{...}}
## GET  /state               -> {"type":"state","tree":...,"digest":...}
## GET  /weaning             -> {"overall":{...},"series":[...],"verdict":...}
## GET  /chronicle           -> time-replay feed (the CHRONICLE view, below)
## POST /objective           <- {"type":"objective","goal":...}
## POST /approval            <- {"type":"approval","id":n,"approved":bool}
## Poll cadence: 1s healthy, 2s after a drop (the WS-reconnect law, restated
## for HTTP), 5s for the world-state panel, 30s for the weaning gauge.

const SERVER_BASE := "http://127.0.0.1:8123"
const POLL_OK_SEC := 1.0
const POLL_RETRY_SEC := 2.0
const STATE_POLL_SEC := 5.0
const WEAN_POLL_SEC := 30.0
const HTTP_TIMEOUT_SEC := 2.0
const FEED_MAX := 20
const CMD_MAX := 64
const SPARK_BUCKETS := 5

const COL_ALLOW := "#6fbf73"
const COL_DENY := "#e05e5e"
const COL_PENDING := "#e8c35a"
const COL_INFO := "#7fb3d5"
const COL_DIM := "#8a8a8a"

const CHRONICLE_VIEW := preload("res://addons/numbat/chronicle_view.gd")

var _events_http: HTTPRequest
var _state_http: HTTPRequest
var _wean_http: HTTPRequest
var _post_http: HTTPRequest
var _post_kind := ""

var _events_busy := false
var _state_busy := false
var _wean_busy := false
var _post_busy := false
var _poll_timer := POLL_OK_SEC
var _poll_interval := POLL_RETRY_SEC
var _state_timer := STATE_POLL_SEC
var _wean_timer := WEAN_POLL_SEC

var _last_event_id := 0
var _decisions: Array = []
var _pending := {}
var _online := false

var _objective_edit: LineEdit
var _send_btn: Button
var _approve_btn: Button
var _deny_btn: Button
var _feed: RichTextLabel
var _state_panel: RichTextLabel
var _wean_panel: RichTextLabel
var _status: Label
var _chronicle_btn: Button
var _chronicle_view: Control


func _ready() -> void:
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	size_flags_horizontal = Control.SIZE_EXPAND_FILL
	custom_minimum_size = Vector2(340, 0)

	var vbox := VBoxContainer.new()
	vbox.set_anchors_preset(Control.PRESET_FULL_RECT)
	vbox.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_theme_constant_override("separation", 6)
	add_child(vbox)

	var title := Label.new()
	title.text = "NUMBAT - decision dock"
	vbox.add_child(title)

	var obj_row := HBoxContainer.new()
	obj_row.add_theme_constant_override("separation", 6)
	vbox.add_child(obj_row)

	_objective_edit = LineEdit.new()
	_objective_edit.placeholder_text = "objective..."
	_objective_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_objective_edit.text_submitted.connect(_on_send_objective)
	obj_row.add_child(_objective_edit)

	_send_btn = Button.new()
	_send_btn.text = "Send objective"
	_send_btn.pressed.connect(_on_send_objective)
	obj_row.add_child(_send_btn)

	vbox.add_child(_mk_caption("Decision feed (ledger tail)"))

	_feed = RichTextLabel.new()
	_feed.bbcode_enabled = true
	_feed.scroll_following = true
	_feed.selection_enabled = true
	_feed.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_feed.custom_minimum_size = Vector2(0, 130)
	vbox.add_child(_feed)

	var btn_row := HBoxContainer.new()
	btn_row.add_theme_constant_override("separation", 6)
	vbox.add_child(btn_row)

	_approve_btn = Button.new()
	_approve_btn.text = "Approve"
	_approve_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_approve_btn.disabled = true
	_approve_btn.pressed.connect(_on_verdict.bind(true))
	btn_row.add_child(_approve_btn)

	_deny_btn = Button.new()
	_deny_btn.text = "Deny"
	_deny_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_deny_btn.disabled = true
	_deny_btn.pressed.connect(_on_verdict.bind(false))
	btn_row.add_child(_deny_btn)

	vbox.add_child(_mk_caption("World state (scene digest)"))

	_state_panel = RichTextLabel.new()
	_state_panel.bbcode_enabled = true
	_state_panel.selection_enabled = true
	_state_panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_state_panel.custom_minimum_size = Vector2(0, 110)
	vbox.add_child(_state_panel)

	vbox.add_child(_mk_caption("Weaning (local vs escalated)"))

	_wean_panel = RichTextLabel.new()
	_wean_panel.bbcode_enabled = true
	_wean_panel.selection_enabled = true
	_wean_panel.custom_minimum_size = Vector2(0, 64)
	vbox.add_child(_wean_panel)

	var chron_row := HBoxContainer.new()
	chron_row.add_theme_constant_override("separation", 6)
	vbox.add_child(chron_row)

	_chronicle_btn = Button.new()
	_chronicle_btn.text = "CHRONICLE"
	_chronicle_btn.toggle_mode = true
	_chronicle_btn.tooltip_text = "Time-replay view over the ledger. Always REPLAY - read-only."
	_chronicle_btn.toggled.connect(_on_chronicle_toggled)
	chron_row.add_child(_chronicle_btn)

	_status = Label.new()
	_status.text = "seam: connecting..."
	_status.add_theme_color_override("font_color", Color(0.7, 0.7, 0.7))
	vbox.add_child(_status)

	_events_http = _mk_http()
	_state_http = _mk_http()
	_wean_http = _mk_http()
	_post_http = _mk_http()
	_events_http.request_completed.connect(_on_events_response)
	_state_http.request_completed.connect(_on_state_response)
	_wean_http.request_completed.connect(_on_weaning_response)
	_post_http.request_completed.connect(_on_post_response)

	_render_feed()
	_state_panel.append_text("[color=%s]waiting for /state ...[/color]" % COL_DIM)
	_wean_panel.append_text("[color=%s]waiting for /weaning ...[/color]" % COL_DIM)


func _mk_http() -> HTTPRequest:
	var h := HTTPRequest.new()
	h.timeout = HTTP_TIMEOUT_SEC
	h.use_threads = true
	add_child(h)
	return h


func _mk_caption(text: String) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_color_override("font_color", Color(0.55, 0.55, 0.55))
	return l


func _process(delta: float) -> void:
	_poll_timer += delta
	if _poll_timer >= _poll_interval and not _events_busy:
		_poll_timer = 0.0
		_poll_events()
	_state_timer += delta
	if _state_timer >= STATE_POLL_SEC and not _state_busy:
		_state_timer = 0.0
		_poll_state()
	_wean_timer += delta
	if _wean_timer >= WEAN_POLL_SEC and not _wean_busy:
		_wean_timer = 0.0
		_poll_weaning()


# ---------------------------------------------------------------- seam: GET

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
		_poll_interval = POLL_RETRY_SEC
		return
	_poll_interval = POLL_OK_SEC
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_set_online(false, "bad /events payload")
		return
	_set_online(true, "")
	for ev in data.get("events", []):
		_handle_event(ev)
	_last_event_id = int(data.get("last", _last_event_id))
	_sync_pending(data.get("pending", {}))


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
		_show_state(data)


func _poll_weaning() -> void:
	_wean_busy = true
	var err := _wean_http.request(SERVER_BASE + "/weaning")
	if err != OK:
		_wean_busy = false
		_show_weaning_error("poll rejected (%d)" % err)


func _on_weaning_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_wean_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_show_weaning_error("drop (result=%d code=%d)" % [result, response_code])
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_show_weaning_error("bad /weaning payload")
		return
	if data.has("error"):
		_show_weaning_error(str(data["error"]))
		return
	_show_weaning(data)


func _show_weaning(data: Dictionary) -> void:
	var ov = data.get("overall", {})
	var overall: Dictionary = ov if typeof(ov) == TYPE_DICTIONARY else {}
	var verdict := str(data.get("verdict", "?"))
	var headline := "local %s | escalated %s | rounds %s" % [
		_pct_txt(overall.get("local_pct")),
		_pct_txt(overall.get("escalation_rate")),
		str(overall.get("rounds", "?"))]
	var badge := "[color=%s][b]%s[/b][/color]" % [_verdict_color(verdict), verdict.to_upper()]
	var spark := _wean_sparkline(data.get("series", []))
	_wean_panel.clear()
	_wean_panel.append_text("%s  %s\n%s\n" % [headline, badge, spark])


func _wean_sparkline(series) -> String:
	if typeof(series) != TYPE_ARRAY or (series as Array).is_empty():
		return "[color=%s]no series yet[/color]" % COL_DIM
	var arr: Array = series
	var start := maxi(0, arr.size() - SPARK_BUCKETS)
	var parts := PackedStringArray()
	for i in range(start, arr.size()):
		var pct := "--"
		var b = arr[i]
		if typeof(b) == TYPE_DICTIONARY:
			pct = _pct_txt((b as Dictionary).get("local_pct"))
		parts.append("b%d %s" % [i - start + 1, pct])
	return "[color=#c8c8c8]%s[/color]" % " ".join(parts)


func _verdict_color(verdict: String) -> String:
	match verdict.to_lower():
		"weaned":
			return COL_ALLOW
		"partial":
			return COL_PENDING
		"attached":
			return COL_DENY
	return COL_DIM


func _pct_txt(v) -> String:
	if typeof(v) != TYPE_FLOAT and typeof(v) != TYPE_INT:
		return "--"
	return "%d%%" % int(round(float(v) * 100.0))


func _show_weaning_error(note: String) -> void:
	_wean_panel.clear()
	_wean_panel.append_text("[color=%s]weaning unavailable - %s[/color]" % [COL_DIM, note])


# --------------------------------------------------------------- seam: POST

func _post(path: String, payload: Dictionary, kind: String) -> void:
	if _post_busy:
		return
	_post_busy = true
	_post_kind = kind
	var err := _post_http.request(
		SERVER_BASE + path,
		PackedStringArray(["Content-Type: application/json"]),
		HTTPClient.METHOD_POST,
		JSON.stringify(payload))
	if err != OK:
		_post_busy = false
		_post_kind = ""
		_set_online(false, "post rejected (%d)" % err)


func _on_post_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	var kind := _post_kind
	_post_busy = false
	_post_kind = ""
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_set_online(false, "post %s failed (result=%d code=%d)" % [kind, result, response_code])


# ------------------------------------------------------------------ actions

func _on_send_objective(text: String = "") -> void:
	var goal := text
	if goal.is_empty():
		goal = _objective_edit.text
	goal = goal.strip_edges()
	if goal.is_empty():
		return
	_post("/objective", {"type": "objective", "goal": goal}, "objective")


func _on_verdict(approved: bool) -> void:
	if _pending.is_empty():
		return
	var id := int(_pending.get("id", -1))
	_post("/approval", {"type": "approval", "id": id, "approved": approved}, "approval")
	_status.text = "approval sent: id=%d %s" % [id, "APPROVE" if approved else "DENY"]
	_pending = {}
	_refresh_buttons()
	_render_feed()


## CHRONICLE — the time-replay view, a child Control covering this dock.
## It is read-only by law (always REPLAY); toggling it never touches the seam.
func _on_chronicle_toggled(pressed: bool) -> void:
	if _chronicle_view == null:
		_chronicle_view = CHRONICLE_VIEW.new()
		_chronicle_view.name = "Chronicle"
		_chronicle_view.visible = false
		add_child(_chronicle_view)
	_chronicle_view.visible = pressed


# ------------------------------------------------------------------- events

func _handle_event(ev) -> void:
	if typeof(ev) != TYPE_DICTIONARY:
		return
	match str(ev.get("type", "")):
		"decision":
			_decisions.append(ev)
			while _decisions.size() > FEED_MAX:
				_decisions.pop_front()
			_render_feed()
		"approval_request":
			_pending = ev.duplicate()
			_render_feed()
			_refresh_buttons()
		"approval":
			_status.text = "id=%d %s" % [int(ev.get("id", -1)), "approved" if ev.get("approved", false) else "DENIED"]
		"applied":
			_status.text = "edit applied (digest %s) - reload demo/demo.tscn" % str(ev.get("digest", "?"))
			_state_timer = STATE_POLL_SEC
		"objective":
			_status.text = "objective: %s" % str(ev.get("goal", ""))
		"state":
			_show_state(ev)


func _sync_pending(p) -> void:
	if typeof(p) != TYPE_DICTIONARY or p.is_empty():
		if not _pending.is_empty():
			_pending = {}
			_refresh_buttons()
			_render_feed()
		return
	if int(p.get("id", -1)) != int(_pending.get("id", -2)):
		_pending = p.duplicate()
		_render_feed()
		_refresh_buttons()


# ------------------------------------------------------------------ visuals

func _refresh_buttons() -> void:
	var has_pending := not _pending.is_empty()
	_approve_btn.disabled = not has_pending
	_deny_btn.disabled = not has_pending


func _render_feed() -> void:
	_feed.clear()
	if _decisions.is_empty() and _pending.is_empty():
		_feed.append_text("[color=%s]no decisions yet[/color]" % COL_DIM)
		return
	for d in _decisions:
		_feed.append_text(_decision_line(d) + "\n")
	if not _pending.is_empty():
		_feed.append_text("\n" + _pending_line(_pending) + "\n")


func _decision_line(d: Dictionary) -> String:
	var dec := str(d.get("decision", "?")).to_upper()
	var col := COL_ALLOW if dec.begins_with("ALLOW") else COL_DENY
	var cmd := _clip(str(d.get("command", "")))
	return "[color=%s]R%s %s[/color] p=%s [color=#c8c8c8]%s[/color]" % [
		col, str(d.get("round", "?")), dec, str(d.get("p", "?")), cmd]


func _pending_line(p: Dictionary) -> String:
	var cmd := _clip(str(p.get("command", "")))
	var h := str(p.get("command", "")).md5_text().substr(0, 8)
	return "[color=%s][b]PENDING id=%s tier=%s p=%s #%s[/b][/color]\n[color=#dddddd]%s[/color]" % [
		COL_PENDING, str(p.get("id", "?")), str(p.get("tier", "?")), str(p.get("p", "?")), h, cmd]


func _show_state(data: Dictionary) -> void:
	_state_panel.clear()
	var digest := str(data.get("digest", "?"))
	var tree := str(data.get("tree", "(none)"))
	_state_panel.append_text("[color=%s]digest %s[/color]\n%s" % [COL_INFO, digest, tree.replace("\n", "\n")])


func _set_online(on: bool, note: String) -> void:
	if on == _online and note.is_empty():
		return
	_online = on
	if on:
		_status.text = "seam: online (127.0.0.1:8123)"
		_status.add_theme_color_override("font_color", Color(0.5, 0.8, 0.55))
	else:
		_status.text = "seam: offline - retrying every %ds (%s)" % [int(POLL_RETRY_SEC), note]
		_status.add_theme_color_override("font_color", Color(0.85, 0.5, 0.45))


func _clip(s: String) -> String:
	if s.length() > CMD_MAX:
		return s.substr(0, CMD_MAX - 3) + "..."
	return s
