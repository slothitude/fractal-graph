@tool
extends Control
## TELEGRAM — SPEC-35 §3.5 screen C (M5): the escalation channel, as the
## daemon's ledger tells it.
##
## numbat-telegramd owns Telegram (VISION-8 §4: never TDLib in GDScript; the
## gateway converts, Godot renders). Its tg-ledger.jsonl is the binding/audit
## plane (SPEC-37 §3.2): one self-hashed line per record — chat-bind /
## chat-unbind / esc-open / esc-response / esc-resolved / notify-sent /
## proposal-in / digest-sent / refused. The view is a dumb renderer over
## GET /telegram's projection of that file (BIBLE 12: Godot is not the source
## of truth — the server even does the expiry math, `expired` + `expires_in_s`
## arrive already computed against the server's clock).
##
## THE HONESTY LAWS: the live ledger lives on Lappy with the daemon, NOT here,
## so the feed names its own source — FIXTURE (a frozen snapshot) renders amber
## with the word, LEDGER renders cyan with the word; a fixture is never
## presented as live. Command TEXT appears nowhere in this ledger (hash8 only,
## SPEC-37 §3.2), so nothing secret can leak through the view; owner free text
## is hash-only and the screen says so ("never executed").
##
## THE TAXONOMY (VISION-8 §3C): every timeline line is tagged in WORDS —
## APPROVAL REQUEST / HUMAN COMMAND / AGENT MESSAGE / SYSTEM EVENT — tag text
## + colour, never colour alone (BIBLE 17). Unresolved escalations say
## UNRESOLVED, not 0%; refusals are counted in words; an expired-but-unresolved
## escalation says EXPIRED (the server's math, honestly rendered).
##
## THE LIVE LAW: cyan header, MODE: LIVE — never CHRONICLE's amber REPLAY,
## never NAV's blue PROJECTION. Read-only: the view only ever GETs (the source
## scan in telegram_smoke.gd bans every POST path).
##
## BIBLE laws: 9 screens · 12 (react to real Numbat events; the daemon is the
## source) · 5 palette · 16 (stop work while hidden; 5s cadence, not every
## frame) · 17 (every status is word + colour).

const SERVER_BASE := "http://127.0.0.1:8123"
const TG_POLL_SEC := 5.0        # a sane cadence, not every frame (BIBLE 16)
const HTTP_TIMEOUT_SEC := 3.0
const TIMELINE_MAX := 40        # rendered lines, newest-first
const RESPONSES_MAX := 12       # rendered response legs, newest-first

const COL_BG := "#090d12"        # BIBLE.md 5 — the visual language
const COL_BG2 := "#101820"
const COL_PANEL := "#151f29"
const COL_TEXT := "#e2eaf0"
const COL_DIM := "#8394a2"
const COL_CYAN := "#38d6d0"
const COL_GREEN := "#75d69a"
const COL_AMBER := "#f3b65b"
const COL_RED := "#ed6969"
const COL_BLUE := "#648db7"

var _tg_http: HTTPRequest
var _tg_busy := false
var _tg_timer := TG_POLL_SEC
var _online := false

var _status_label: Label
var _source_label: Label
var _chats_label: RichTextLabel
var _timeline_label: RichTextLabel
var _state_label: RichTextLabel
var _message: RichTextLabel


func _ready() -> void:
	_build_ui()


## Idempotent: safe to call twice (a headless driver calls it directly,
## because a SceneTree script that quits in _initialize never reaches _ready).
func _build_ui() -> void:
	if _chats_label != null:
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
	title.text = "NUMBAT OS — TELEGRAM"
	title.add_theme_color_override("font_color", Color(COL_TEXT))
	title.add_theme_font_size_override("font_size", 24)
	head.add_child(title)

	var mode := Label.new()
	mode.name = "ModeLabel"
	mode.text = "MODE: LIVE"
	mode.add_theme_color_override("font_color", Color(COL_CYAN))
	mode.add_theme_font_size_override("font_size", 15)
	head.add_child(mode)

	_source_label = Label.new()
	_source_label.name = "SourceLabel"
	_source_label.text = "source: —"
	_source_label.add_theme_color_override("font_color", Color(COL_DIM))
	_source_label.add_theme_font_size_override("font_size", 13)
	head.add_child(_source_label)

	_status_label = Label.new()
	_status_label.name = "StatusLabel"
	_status_label.text = "seam: connecting..."
	_status_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_status_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_status_label.add_theme_color_override("font_color", Color(COL_DIM))
	_status_label.add_theme_font_size_override("font_size", 13)
	head.add_child(_status_label)

	# -- the honest-state message (empty / error) ---------------------------
	_message = RichTextLabel.new()
	_message.name = "Message"
	_message.bbcode_enabled = true
	_message.selection_enabled = true
	_message.fit_content = true
	_message.visible = false
	vbox.add_child(_message)

	# -- the three panes (VISION-8 §3C: list / timeline / info) -------------
	var panes := HBoxContainer.new()
	panes.name = "Panes"
	panes.size_flags_vertical = Control.SIZE_EXPAND_FILL
	panes.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panes.add_theme_constant_override("separation", 8)
	vbox.add_child(panes)

	_chats_label = _mk_pane(panes, "ChatsPane", "CHATS — BINDING", "")
	_timeline_label = _mk_pane(panes, "TimelinePane", "TIMELINE — THE LEG STREAM", "")
	_state_label = _mk_pane(panes, "StatePane", "OPEN · RESPONSES · REFUSALS", "")

	_tg_http = _mk_http()
	_tg_http.request_completed.connect(_on_tg_response)

	visibility_changed.connect(_on_visibility)
	_render_empty()


func _mk_http() -> HTTPRequest:
	var h := HTTPRequest.new()
	h.timeout = HTTP_TIMEOUT_SEC
	h.use_threads = true
	add_child(h)
	return h


## One bordered pane: a caption over a scrolling read-only text body.
func _mk_pane(parent: Container, pane_name: String, caption: String,
		seed_line: String) -> RichTextLabel:
	var panel := PanelContainer.new()
	panel.name = "%sPanel" % pane_name
	var sb := StyleBoxFlat.new()
	sb.bg_color = Color(COL_PANEL)
	sb.set_corner_radius_all(4)
	sb.set_border_width_all(1)
	sb.border_color = Color(COL_DIM, 0.18)
	sb.content_margin_left = 10
	sb.content_margin_right = 10
	sb.content_margin_top = 6
	sb.content_margin_bottom = 6
	panel.add_theme_stylebox_override("panel", sb)
	panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	panel.size_flags_stretch_ratio = 1.0

	var box := VBoxContainer.new()
	box.name = "Box"
	box.add_theme_constant_override("separation", 4)
	panel.add_child(box)

	var cap := Label.new()
	cap.name = "Caption"
	cap.text = caption
	cap.add_theme_color_override("font_color", Color(COL_DIM))
	cap.add_theme_font_size_override("font_size", 12)
	box.add_child(cap)

	var body := RichTextLabel.new()
	body.name = pane_name
	body.bbcode_enabled = true
	body.selection_enabled = true
	body.scroll_following = false
	body.size_flags_vertical = Control.SIZE_EXPAND_FILL
	body.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	body.text = seed_line
	box.add_child(body)

	parent.add_child(panel)
	return body


# ------------------------------------------------------------------ polling

func _process(delta: float) -> void:
	if not is_visible_in_tree():
		return      # BIBLE.md 16: stop work for off-screen components
	_tg_timer += delta
	if _tg_timer >= TG_POLL_SEC and not _tg_busy:
		_tg_timer = 0.0
		_poll_tg()


func _on_visibility() -> void:
	if visible:
		_tg_timer = TG_POLL_SEC   # first frame after (re)showing: poll


func _poll_tg() -> void:
	_tg_busy = true
	var err := _tg_http.request(SERVER_BASE + "/telegram")
	if err != OK:
		_tg_busy = false
		_set_online(false, "poll rejected (%d)" % err)


func _on_tg_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_tg_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_set_online(false, "drop (result=%d code=%d)" % [result, response_code])
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_set_online(false, "bad /telegram payload")
		return
	_set_online(true, "")
	apply_telegram_payload(data)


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


# ------------------------------------------------------- payload (the door)

## Feed a /telegram response straight in (also the headless smoke's door).
## The three panes are POOLED: fixed layout, text updated in place — a re-poll
## never rebuilds the tree (BIBLE 16).
func apply_telegram_payload(data: Dictionary) -> void:
	if data.has("error"):
		_show_error(str(data["error"]))
		return
	var exists := bool(data.get("exists", false))
	var seen := int(data.get("records_seen", 0))
	if not exists and seen == 0:
		_render_empty()
		return
	_message.visible = false
	_set_source(data)
	_render_chats(data)
	_render_timeline(data)
	_render_state(data)


## The honesty badge: FIXTURE (frozen snapshot) in amber with the word, LEDGER
## in cyan with the word — a fixture is never dressed up as live.
func _set_source(data: Dictionary) -> void:
	var src := str(data.get("source", ""))
	if src == "ledger":
		_source_label.text = "SOURCE: LEDGER (live file)"
		_source_label.add_theme_color_override("font_color", Color(COL_CYAN))
	elif src == "fixture":
		_source_label.text = "SOURCE: FIXTURE (frozen snapshot — not live)"
		_source_label.add_theme_color_override("font_color", Color(COL_AMBER))
	else:
		_source_label.text = "SOURCE: UNKNOWN"
		_source_label.add_theme_color_override("font_color", Color(COL_DIM))


# ------------------------------------------------------------------- panes

func _render_chats(data: Dictionary) -> void:
	var txt := ""
	var binding: Dictionary = data.get("binding", {}) if typeof(data.get("binding", {})) == TYPE_DICTIONARY else {}
	var chats: Array = data.get("chats", []) if typeof(data.get("chats", [])) == TYPE_ARRAY else []
	if chats.is_empty():
		txt += "[color=%s]no chat bound[/color]\n" % COL_DIM
		txt += "[color=%s]binding is a console act (--bind-chat), never a DM[/color]\n" % COL_DIM
	for ch in chats:
		if typeof(ch) != TYPE_DICTIONARY:
			continue
		var c: Dictionary = ch
		var state := str(c.get("state", "unknown")).to_upper()
		var col := COL_GREEN if state == "BOUND" else COL_DIM
		txt += "[color=%s]chat %s[/color] · owner %s\n" % [
			COL_TEXT, _dash(c.get("chat_id")), _dash(c.get("owner_user_id"))]
		txt += "  [color=%s]%s[/color] [color=%s]· bound by %s · at %s[/color]\n" % [
			col, state, COL_DIM, _dash(c.get("bound_by")), _when(c.get("bound_at"))]
	if not binding.is_empty() and str(binding.get("state", "")) == "bound":
		txt += "[color=%s]serving chat %s (owner %s)[/color]\n" % [
			COL_CYAN, _dash(binding.get("chat_id")), _dash(binding.get("owner_user_id"))]
	_chats_label.text = txt


func _render_timeline(data: Dictionary) -> void:
	var timeline: Array = data.get("timeline", []) if typeof(data.get("timeline", [])) == TYPE_ARRAY else []
	if timeline.is_empty():
		_timeline_label.text = "[color=%s]no legs yet — the ledger has no records[/color]" % COL_DIM
		return
	var txt := ""
	var start := maxi(0, timeline.size() - TIMELINE_MAX)
	var lines := timeline.slice(start)      # ledger order; render newest-first
	lines.reverse()
	for item in lines:
		if typeof(item) != TYPE_DICTIONARY:
			continue
		txt += _timeline_line(item as Dictionary) + "\n"
	_timeline_label.text = txt


## One timeline line: the taxonomy tag in words first — tag + colour, never
## colour alone (BIBLE 17).
func _timeline_line(t: Dictionary) -> String:
	var kind := str(t.get("kind", "?"))
	var tag := str(t.get("tag", "SYSTEM EVENT"))
	var esc := ""
	if t.get("esc_id") != null:
		esc = " esc#%d" % int(t.get("esc_id"))
	var detail := ""
	match kind:
		"esc-open":
			detail = "tier %s · hash %s · %s" % [_dash(t.get("tier")),
				_dash(t.get("hash8")), _expiry_words(t)]
			return "[color=%s]%s[/color][color=%s]%s[/color] [color=%s]%s · %s[/color]" % [
				COL_AMBER, tag, COL_DIM, esc, COL_TEXT, detail, _when(t.get("ts"))]
		"esc-response":
			var how := _dash(t.get("how", "?"))
			var col := COL_RED if how.begins_with("rejected") else COL_CYAN
			detail = "%s → %s" % [how, _decision_words(t)]
			return "[color=%s]%s[/color][color=%s]%s[/color] [color=%s]%s · %s[/color]" % [
				col, tag, COL_DIM, esc, col, detail, _when(t.get("ts"))]
		"esc-resolved", "notify-sent":
			detail = "%s%s" % [kind, "" if t.get("decision") == null
				else " → %s" % str(t.get("decision")).to_upper()]
			return "[color=%s]%s[/color][color=%s]%s[/color] [color=%s]%s · %s[/color]" % [
				COL_BLUE, tag, COL_DIM, esc, COL_TEXT, detail, _when(t.get("ts"))]
		"refused":
			return "[color=%s]%s[/color] [color=%s]refused: %s · %s[/color]" % [
				COL_RED, tag, COL_RED, _dash(t.get("reason")), _when(t.get("ts"))]
		"proposal-in":
			return "[color=%s]%s[/color] [color=%s]proposal #%s — hash only, never executed · %s[/color]" % [
				COL_AMBER, tag, COL_DIM, _dash(t.get("proposal_id")), _when(t.get("ts"))]
		"digest-sent":
			return "[color=%s]%s[/color] [color=%s]digest sent · %s[/color]" % [
				COL_BLUE, tag, COL_DIM, _when(t.get("ts"))]
		"chat-bind":
			return "[color=%s]%s[/color] [color=%s]chat %s bound by %s · %s[/color]" % [
				COL_GREEN, tag, COL_DIM, _dash(t.get("chat_id")),
				_dash(t.get("bound_by")), _when(t.get("ts"))]
		"chat-unbind":
			return "[color=%s]%s[/color] [color=%s]chat %s unbound · %s[/color]" % [
				COL_DIM, tag, COL_DIM, _dash(t.get("chat_id")), _when(t.get("ts"))]
		_:
			return "[color=%s]%s[/color] [color=%s]%s · %s[/color]" % [
				COL_DIM, tag, COL_DIM, _dash(kind), _when(t.get("ts"))]


func _render_state(data: Dictionary) -> void:
	var txt := ""

	# -- OPEN ESCALATIONS: hash8 + the server's expiry math -----------------
	var open: Array = data.get("open", []) if typeof(data.get("open", [])) == TYPE_ARRAY else []
	txt += "[color=%s][b]OPEN ESCALATIONS (%d)[/b][/color]\n" % [COL_AMBER, open.size()]
	if open.is_empty():
		txt += "[color=%s]none pending — silence never left a dangling ask[/color]\n" % COL_DIM
	for o in open:
		if typeof(o) != TYPE_DICTIONARY:
			continue
		var d: Dictionary = o
		var state: String = _expiry_words(d)
		var col := COL_AMBER
		if bool(d.get("expired", false)):
			state = "EXPIRED %ss ago" % maxi(0, -int(d.get("expires_in_s", 0)))
			col = COL_RED
		txt += "[color=%s]esc#%s[/color] tier %s hash [color=%s]%s[/color] — [color=%s]%s[/color]\n" % [
			COL_TEXT, _dash(d.get("esc_id")), _dash(d.get("tier")),
			COL_CYAN, _dash(d.get("hash8")), col, state]

	# -- RECENT RESPONSES: how + decision, word + colour ---------------------
	var responses: Array = data.get("responses", []) if typeof(data.get("responses", [])) == TYPE_ARRAY else []
	txt += "\n[color=%s][b]RECENT RESPONSES[/b][/color]\n" % COL_CYAN
	if responses.is_empty():
		txt += "[color=%s]no human legs yet — nothing tapped, nothing typed[/color]\n" % COL_DIM
	var start := maxi(0, responses.size() - RESPONSES_MAX)
	var rows := responses.slice(start)
	rows.reverse()
	for r in rows:
		if typeof(r) != TYPE_DICTIONARY:
			continue
		var d: Dictionary = r
		txt += "esc#%s [color=%s]%s[/color] → [color=%s]%s[/color]\n" % [
			_dash(d.get("esc_id")), _how_color(str(d.get("how", "?"))),
			_dash(d.get("how")), _decision_color(d.get("decision")),
			_decision_words(d)]

	# -- REFUSALS + PROPOSALS ------------------------------------------------
	var ref: Dictionary = data.get("refusals", {}) if typeof(data.get("refusals", {})) == TYPE_DICTIONARY else {}
	var refused := int(ref.get("count", 0))
	if refused > 0:
		txt += "\n[color=%s][b]REFUSED: %d[/b][/color] [color=%s]last: %s[/color]\n" % [
			COL_RED, refused, COL_DIM, _dash(ref.get("last_reason"))]
	else:
		txt += "\n[color=%s][b]REFUSED: 0[/b][/color] [color=%s]none ledgered[/color]\n" % [
			COL_DIM, COL_DIM]
	var proposals: Dictionary = data.get("proposals", {}) if typeof(data.get("proposals", {})) == TYPE_DICTIONARY else {}
	var pcount := int(proposals.get("count", 0))
	txt += "[color=%s]PROPOSALS: %d[/color] [color=%s]— free text is never ledgered, never executed[/color]\n" % [
		COL_AMBER, pcount, COL_DIM]

	# -- the ledger's own tally ----------------------------------------------
	txt += "[color=%s]ledger: %s records seen · %s skipped (unknown kinds)[/color]" % [
		COL_DIM, _dash(data.get("records_seen")), _dash(data.get("records_skipped"))]
	_state_label.text = txt


## The countdown/expiry phrasing for an esc-open — the server already did the
## math (expires_in_s is signed); the view only words it.
func _expiry_words(d: Dictionary) -> String:
	var left = d.get("expires_in_s")
	if left == null:
		return "no expiry recorded"
	if bool(d.get("expired", false)):
		return "EXPIRED %ss ago" % maxi(0, -int(left))
	return "expires in %ss" % maxi(0, int(left))


## The decision word for a response leg — None means UNRESOLVED (a rejection
## never resolves an escalation; the ask stays open). Never colour-only.
func _decision_words(d: Dictionary) -> String:
	var v = d.get("decision")
	if v == null:
		return "UNRESOLVED"
	return _bbcode_escape(str(v).to_upper())


func _decision_color(v) -> String:
	if v == null:
		return COL_AMBER
	match str(v).to_lower():
		"approved":
			return COL_GREEN
		"denied", "expired":
			return COL_RED
	return COL_DIM


func _how_color(how: String) -> String:
	if how.begins_with("rejected"):
		return COL_RED
	if how == "typed-confirm" or how == "tap-approve":
		return COL_CYAN
	if how == "tap-deny" or how == "silence-expiry":
		return COL_RED
	return COL_DIM


# ------------------------------------------------------------------ helpers

## Every feed value renders through here: nulls become the honest dash, and
## the string is bracket-escaped — feed data is text, never markup (the
## approvals law; a reason containing '[' must render literally).
func _dash(v) -> String:
	if v == null:
		return "-"
	return _bbcode_escape(str(v))


func _when(ts) -> String:
	if ts == null or not (float(ts) > 0.0):
		return "—"
	var d := Time.get_datetime_dict_from_unix_time(int(ts))
	return "%04d-%02d-%02d %02d:%02d:%02d UTC" % [d.year, d.month, d.day,
		d.hour, d.minute, d.second]


## One-shot bracket escape (approvals_view's two-pass law): feed strings are
## data, never markup — a reason or hash containing '[' renders literally.
func _bbcode_escape(s: String) -> String:
	return s.replace("]", "").replace("[", "") \
		.replace("", "[rb]").replace("", "[lb]")


func _render_empty() -> void:
	_message.visible = true
	_message.clear()
	_message.append_text("[color=%s]no telegram ledger yet — the daemon's tg-ledger.jsonl is not reachable here (it lives on Lappy); nothing invented[/color]" % COL_DIM)
	for lbl in [_chats_label, _timeline_label, _state_label]:
		lbl.text = ""


func _show_error(error: String) -> void:
	_message.visible = true
	_message.clear()
	_message.append_text("[color=%s]telegram unavailable — %s[/color]" % [COL_DIM, _bbcode_escape(error)])
