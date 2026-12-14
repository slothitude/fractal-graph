@tool
extends Control
## NODES — SPEC-35 §3.2 screen G: every Numbat MACHINE.
##
## CPU/RAM · GPU + VRAM · model servers · runtimes · network · health, one
## card per machine (BIBLE.md 9F). v1 data is GET /nodes: THIS machine's
## live telemetry (stdlib counts/loads — the seam's side) plus the DECLARED
## inventory the fixture projects from SPEC-36's registry and capacity table
## (llama-swap :8180 on Lappy, d1-2B :8081 here, ...). Every other host ships
## UNREACHABLE until remote telemetry is gated in (SPEC-35 §5.2) — grey, with
## the reason, never with invented numbers.
##
## THE HONESTY LAWS: live is live and declared is declared, and the two never
## blur — measured numbers sit on meters and text that say what they are;
## declarations are always cited "declared (SPEC-36)"; an unreachable card
## has NO meters at all (a drawn bar with no data would look like a fact) and
## prints "no telemetry — nothing measured here". The GPU line says "not
## probed" rather than 0% — v1 honestly cannot see VRAM. Unavailable values
## render a dash, never a zero that looks like a fact.
##
## THE LIVE LAW: cyan header, MODE: LIVE — never CHRONICLE's amber REPLAY,
## never NAV's blue PROJECTION. Read-only: the view only ever GETs (the
## source scan in nodes_smoke.gd bans every POST path).
##
## BIBLE laws: 9F node topology · 5 palette (grey = inactive, cyan = live) ·
## 13 draw, don't picture (utilisation as drawn meters, no artwork imports) ·
## 16 (stop work while hidden; update at a sane cadence, not every frame) ·
## 17 (every badge is word + colour, never colour alone).

const SERVER_BASE := "http://127.0.0.1:8123"
const NODES_POLL_SEC := 5.0      # telemetry: a sane cadence, not every frame (BIBLE 16)
const HTTP_TIMEOUT_SEC := 3.0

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

var _nodes_http: HTTPRequest
var _nodes_busy := false
var _nodes_timer := NODES_POLL_SEC
var _online := false

var _status_label: Label
var _message: RichTextLabel
var _cards_box: VBoxContainer
var _cards: Dictionary = {}      # machine name -> card dict (pooled, updated in place)


func _ready() -> void:
	_build_ui()


## Idempotent: safe to call twice (a headless driver calls it directly,
## because a SceneTree script that quits in _initialize never reaches _ready).
func _build_ui() -> void:
	if _cards_box != null:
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
	title.text = "NUMBAT OS — NODES"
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

	# -- the honest-state message (empty / error) ---------------------------
	_message = RichTextLabel.new()
	_message.name = "Message"
	_message.bbcode_enabled = true
	_message.selection_enabled = true
	_message.fit_content = true
	_message.visible = false
	vbox.add_child(_message)

	# -- the machine cards --------------------------------------------------
	var scroll := ScrollContainer.new()
	scroll.name = "Scroll"
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	vbox.add_child(scroll)

	_cards_box = VBoxContainer.new()
	_cards_box.name = "Cards"
	_cards_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_cards_box.add_theme_constant_override("separation", 8)
	scroll.add_child(_cards_box)

	_nodes_http = _mk_http()
	_nodes_http.request_completed.connect(_on_nodes_response)

	visibility_changed.connect(_on_visibility)
	_render_empty()


func _mk_http() -> HTTPRequest:
	var h := HTTPRequest.new()
	h.timeout = HTTP_TIMEOUT_SEC
	h.use_threads = true
	add_child(h)
	return h


# ------------------------------------------------------------------ polling

func _process(delta: float) -> void:
	if not is_visible_in_tree():
		return      # BIBLE.md 16: stop work for off-screen components
	_nodes_timer += delta
	if _nodes_timer >= NODES_POLL_SEC and not _nodes_busy:
		_nodes_timer = 0.0
		_poll_nodes()


func _on_visibility() -> void:
	if visible:
		_nodes_timer = NODES_POLL_SEC   # first frame after (re)showing: poll


func _poll_nodes() -> void:
	_nodes_busy = true
	var err := _nodes_http.request(SERVER_BASE + "/nodes")
	if err != OK:
		_nodes_busy = false
		_set_online(false, "poll rejected (%d)" % err)


func _on_nodes_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_nodes_busy = false
	if result != HTTPRequest.RESULT_SUCCESS or response_code != 200:
		_set_online(false, "drop (result=%d code=%d)" % [result, response_code])
		return
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) != TYPE_DICTIONARY:
		_set_online(false, "bad /nodes payload")
		return
	_set_online(true, "")
	apply_nodes_payload(data)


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

## Feed a /nodes response straight in (also the headless smoke's door).
## Cards are POOLED: one card per machine, created on first sight, updated
## in place afterwards, dropped when the inventory drops the machine.
func apply_nodes_payload(data: Dictionary) -> void:
	if data.has("error"):
		_show_error(str(data["error"]))
		return
	var machines: Array = []
	var lv = data.get("local", null)
	if typeof(lv) == TYPE_DICTIONARY:
		machines.append(lv)
	var hv = data.get("hosts", [])
	if typeof(hv) == TYPE_ARRAY:
		for h in hv:
			if typeof(h) == TYPE_DICTIONARY and machines.size() < 64:
				machines.append(h)
	if machines.is_empty():
		_render_empty()
		return
	_message.visible = false
	for d in machines:
		var card: Dictionary = _upsert_card(str((d as Dictionary).get("name", "?")))
		if str((d as Dictionary).get("reach", "")) == "live":
			_render_live_card(card, d as Dictionary)
		else:
			_render_unreachable_card(card, d as Dictionary)
	_drop_stale_cards(machines)


# ------------------------------------------------------------------- cards

## The pooled card for one machine: created once, updated in place (BIBLE 16:
## pool reusable cards — a re-poll must not rebuild the tree).
func _upsert_card(machine_name: String) -> Dictionary:
	var key := machine_name.to_lower()
	if _cards.has(key):
		return _cards[key]
	var panel := PanelContainer.new()
	panel.name = "Card%s" % machine_name.capitalize().replace(" ", "")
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

	var box := VBoxContainer.new()
	box.name = "Box"
	box.add_theme_constant_override("separation", 4)
	panel.add_child(box)

	var head_row := HBoxContainer.new()
	head_row.name = "HeadRow"
	head_row.add_theme_constant_override("separation", 8)
	box.add_child(head_row)

	var name_label := Label.new()
	name_label.name = "MachineName"
	name_label.text = machine_name
	name_label.add_theme_color_override("font_color", Color(COL_TEXT))
	name_label.add_theme_font_size_override("font_size", 18)
	head_row.add_child(name_label)

	var badge := Label.new()
	badge.name = "Badge"
	badge.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	badge.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	badge.add_theme_font_size_override("font_size", 13)
	head_row.add_child(badge)

	var capacity := Label.new()
	capacity.name = "Capacity"
	capacity.add_theme_color_override("font_color", Color(COL_DIM))
	capacity.add_theme_font_size_override("font_size", 12)
	box.add_child(capacity)

	var meters_grid := GridContainer.new()
	meters_grid.name = "Meters"
	meters_grid.columns = 3
	meters_grid.add_theme_constant_override("h_separation", 10)
	meters_grid.add_theme_constant_override("v_separation", 4)
	box.add_child(meters_grid)

	var body := RichTextLabel.new()
	body.name = "Body"
	body.bbcode_enabled = true
	body.selection_enabled = true
	body.fit_content = true
	box.add_child(body)

	_cards_box.add_child(panel)
	var card := {"panel": panel, "badge": badge, "capacity": capacity,
		"meters_grid": meters_grid, "body": body,
		"meters": {}}
	_cards[key] = card
	return card


func _drop_stale_cards(machines: Array) -> void:
	var keep := {}
	for d in machines:
		keep[str((d as Dictionary).get("name", "?")).to_lower()] = true
	for key in _cards.keys():
		if not keep.has(key):
			var card: Dictionary = _cards[key]
			(card["panel"] as Node).queue_free()
			_cards.erase(key)


## One drawn meter (BIBLE.md 13: draw, don't picture — no artwork imports).
## A meter with no data draws a dashed track, never a fill that reads as 0%.
class Meter extends Control:
	var fraction := -1.0        # -1 = no data
	var bar_color := Color("#38d6d0")

	func set_value(f: float) -> void:
		fraction = clampf(f / 100.0, 0.0, 1.0)
		queue_redraw()

	func set_no_data() -> void:
		fraction = -1.0
		queue_redraw()

	func _draw() -> void:
		var w := size.x
		var h := size.y
		if w <= 0.0 or h <= 0.0:
			return
		draw_rect(Rect2(0, 0, w, h), Color("#101820"), true)
		draw_rect(Rect2(0, 0, w, h), Color("#8394a2", 0.35), false, 1.0)
		if fraction < 0.0:
			var x := 3.0
			while x < w - 3.0:
				draw_line(Vector2(x, h * 0.5), Vector2(minf(x + 4.0, w - 3.0), h * 0.5),
					Color("#8394a2", 0.6), 1.0)
				x += 8.0
			return
		draw_rect(Rect2(0, 0, w * fraction, h), bar_color, true)


func _ensure_meter(card: Dictionary, key: String, caption: String) -> void:
	var meters: Dictionary = card["meters"]
	if meters.has(key):
		return
	var cell := VBoxContainer.new()
	cell.name = "Cell%s" % key.capitalize()
	cell.add_theme_constant_override("separation", 2)
	var cap := Label.new()
	cap.name = "Caption"
	cap.text = caption
	cap.add_theme_color_override("font_color", Color(COL_DIM))
	cap.add_theme_font_size_override("font_size", 11)
	cell.add_child(cap)
	var bar := Meter.new()
	bar.name = "Bar"
	bar.custom_minimum_size = Vector2(96, 10)
	bar.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cell.add_child(bar)
	(card["meters_grid"] as GridContainer).add_child(cell)
	meters[key] = bar


func _meter_color(pct: float) -> String:
	if pct >= 90.0:
		return COL_RED
	if pct >= 75.0:
		return COL_AMBER
	return COL_CYAN


# ---------------------------------------------------------------- rendering

func _render_live_card(card: Dictionary, d: Dictionary) -> void:
	_set_badge(card, "LIVE", COL_CYAN)
	_set_capacity(card, d)
	for key in ["cpu", "ram", "disk"]:
		_ensure_meter(card, key, key.to_upper())
	var meters: Dictionary = card["meters"]
	var txt := ""

	# -- CPU -----------------------------------------------------------
	var cpu_load := -1.0
	var cv = d.get("cpu", null)
	if typeof(cv) == TYPE_DICTIONARY:
		var c: Dictionary = cv
		var count := int(c.get("count", 0))
		var load = c.get("load_pct", null)
		if typeof(load) in [TYPE_FLOAT, TYPE_INT]:
			cpu_load = float(load)
			txt += "[color=%s]CPU[/color] %d cores · load %s%%\n" % [
				COL_TEXT, count, _num(cpu_load)]
			(meters["cpu"] as Meter).bar_color = Color(_meter_color(cpu_load))
			(meters["cpu"] as Meter).set_value(cpu_load)
		else:
			var note := str(c.get("load_note", "unavailable"))
			txt += "[color=%s]CPU[/color] %d cores · load — (%s)\n" % [
				COL_TEXT, count, note]
			(meters["cpu"] as Meter).set_no_data()
	else:
		txt += "[color=%s]CPU — no telemetry[/color]\n" % COL_DIM
		(meters["cpu"] as Meter).set_no_data()

	# -- RAM -----------------------------------------------------------
	var ram_pct := -1.0
	var rv = d.get("ram", null)
	if typeof(rv) == TYPE_DICTIONARY:
		var r: Dictionary = rv
		ram_pct = float(r.get("used_pct", -1.0))
		txt += "[color=%s]RAM[/color] %s total · %s used (%s%%)\n" % [
			COL_TEXT, _bytes(float(r.get("total_bytes", 0.0))),
			_bytes(float(r.get("used_bytes", 0.0))), _num(ram_pct)]
		(meters["ram"] as Meter).bar_color = Color(_meter_color(ram_pct))
		(meters["ram"] as Meter).set_value(ram_pct)
	else:
		txt += "[color=%s]RAM — no telemetry[/color]\n" % COL_DIM
		(meters["ram"] as Meter).set_no_data()

	# -- DISK (free) ----------------------------------------------------
	var dv = d.get("disks", [])
	if typeof(dv) == TYPE_ARRAY and not (dv as Array).is_empty():
		var first: Dictionary = dv[0] if typeof(dv[0]) == TYPE_DICTIONARY else {}
		var free_pct := float(first.get("free_pct", -1.0))
		var used_pct := 100.0 - free_pct if free_pct >= 0.0 else -1.0
		txt += "[color=%s]DISK[/color] %s %s%% free (%s of %s)\n" % [
			COL_TEXT, str(first.get("path", "?")), _num(free_pct),
			_bytes(float(first.get("free_bytes", 0.0))),
			_bytes(float(first.get("total_bytes", 0.0)))]
		(meters["disk"] as Meter).bar_color = Color(_meter_color(used_pct))
		(meters["disk"] as Meter).set_value(free_pct)
	else:
		txt += "[color=%s]DISK — no telemetry[/color]\n" % COL_DIM
		(meters["disk"] as Meter).set_no_data()

	# -- GPU: honestly unprobed in v1 -----------------------------------
	var gv = d.get("gpu", {})
	var gpu_note := ""
	if typeof(gv) == TYPE_DICTIONARY and bool((gv as Dictionary).get("probed", false)):
		gpu_note = "GPU probed"
	else:
		gpu_note = "GPU + VRAM not probed — %s" % (
			str((gv as Dictionary).get("reason", "v1 is local-only")) if typeof(gv) == TYPE_DICTIONARY
			else "v1 is local-only")
	txt += "[color=%s]%s[/color]\n" % [COL_DIM, gpu_note]

	txt += _declared_line(d) + _notes_lines(d)
	_set_body(card, txt)


func _render_unreachable_card(card: Dictionary, d: Dictionary) -> void:
	_set_badge(card, "UNREACHABLE", COL_DIM)
	_set_capacity(card, d)
	for m in (card["meters"] as Dictionary).values():
		(m as Meter).set_no_data()
	var txt := ""
	txt += "[color=%s][b]UNREACHABLE[/b][/color] [color=%s]— %s[/color]\n" % [
		COL_DIM, COL_DIM, str(d.get("reason", "no reason given"))]
	txt += _declared_line(d)
	txt += "[color=%s]no telemetry — nothing measured here, nothing invented[/color]\n" % COL_DIM
	txt += _notes_lines(d)
	_set_body(card, txt)
	# an unreachable card shows no meters: numbers without a source are lies
	for key in ["cpu", "ram", "disk"]:
		if (card["meters"] as Dictionary).has(key):
			var cell := ((card["meters"] as Dictionary)[key] as Control).get_parent()
			if cell != null:
				cell.visible = false


## The DECLARED inventory line — always cited, never mistaken for measurement.
func _declared_line(d: Dictionary) -> String:
	var organs = d.get("organs", [])
	var txt := ""
	if typeof(organs) == TYPE_ARRAY and not (organs as Array).is_empty():
		var parts := PackedStringArray()
		for o in organs:
			if typeof(o) != TYPE_DICTIONARY:
				continue
			parts.append("%s (%s %s)" % [str((o as Dictionary).get("name", "?")),
				str((o as Dictionary).get("kind", "?")),
				str((o as Dictionary).get("tier", "?"))])
		if not parts.is_empty():
			txt += "[color=%s]declared (SPEC-36):[/color] [color=%s]%s[/color]\n" % [
				COL_BLUE, COL_DIM, " · ".join(parts)]
	return txt


func _notes_lines(d: Dictionary) -> String:
	var txt := ""
	var nv = d.get("notes", [])
	if typeof(nv) == TYPE_ARRAY:
		for n in nv:
			txt += "[color=%s]%s[/color]\n" % [COL_AMBER, str(n)]
	return txt


func _set_badge(card: Dictionary, word: String, color: String) -> void:
	var badge: Label = card["badge"]
	badge.text = word
	badge.add_theme_color_override("font_color", Color(color))


func _set_capacity(card: Dictionary, d: Dictionary) -> void:
	var cap: Label = card["capacity"]
	var cv = d.get("capacity", null)
	if typeof(cv) == TYPE_DICTIONARY:
		var c: Dictionary = cv
		var fits = c.get("fits", [])
		var fits_txt := ""
		if typeof(fits) == TYPE_ARRAY and not (fits as Array).is_empty():
			var parts := PackedStringArray()
			for f in fits:
				parts.append(str(f))
			fits_txt = " · fits: %s" % ", ".join(parts)
		cap.text = "%s — %s%s" % [str(c.get("class", "?")),
			str(c.get("note", "")), fits_txt]
		cap.visible = true
	else:
		cap.text = "no declared capacity for this host"
		cap.visible = true


func _set_body(card: Dictionary, txt: String) -> void:
	# an unreachable card hides its meter cells; a live one shows them again
	for key in ["cpu", "ram", "disk"]:
		var meters: Dictionary = card["meters"]
		if meters.has(key):
			((meters[key] as Control).get_parent()).visible = true
	var body: RichTextLabel = card["body"]
	body.clear()
	body.append_text(txt)


func _render_empty() -> void:
	_message.visible = true
	_message.clear()
	_message.append_text("[color=%s]no machine inventory — /nodes returned nothing (fixture missing?); nothing invented here[/color]" % COL_DIM)


func _show_error(error: String) -> void:
	_message.visible = true
	_message.clear()
	_message.append_text("[color=%s]nodes unavailable — %s[/color]" % [COL_DIM, error])


# ------------------------------------------------------------------ helpers

func _num(v: float) -> String:
	return String.num(v, 1).trim_suffix(".0")


func _bytes(v: float) -> String:
	if v <= 0.0:
		return "-"
	const UNITS := ["B", "KiB", "MiB", "GiB", "TiB"]
	var f := v
	var i := 0
	while f >= 1024.0 and i < UNITS.size() - 1:
		f /= 1024.0
		i += 1
	return "%s %s" % [String.num(f, 1), UNITS[i]]
