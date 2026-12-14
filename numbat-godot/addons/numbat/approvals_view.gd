@tool
extends Control
## APPROVALS — SPEC-35 §3.1 screen E: the authority centre.
##
## Every proposed action with who / what / risk / decision / evidence: a
## PENDING card per open approval_request (the full command in monospace,
## its md5[:8] digest, tier, p, round), and a DECIDED list the cards move
## into when the confirming approval event arrives on the feed. Stale
## requests (superseded by a newer one) render as STALE, never clickable.
##
## THE AUTHORITY LAW (BIBLE.md 9D): "An approval button must never imply
## the approval succeeded before the server confirms." APPROVE / DENY here
## only RELAY — the click sends the pending id to the seam — and the card
## flips to APPROVED / DENIED only when the server's approval event lands
## on /events. The click is feedback, never the decision.
##
## THE ONE-POST LAW: this is the deck's ONLY screen allowed to POST, and
## only to /approval {id, approved}. Everything else on this screen is a
## GET. approvals_smoke.gd source-scans the relaxation: exactly one POST
## transport, called only with /approval, and no other seam path anywhere.
##
## THE LIVE LAW: cyan header, MODE: LIVE — never CHRONICLE's amber REPLAY,
## never NAV's blue PROJECTION (BIBLE.md 15: the modes stay unmistakable).
## Buttons disable with nothing pending (mirroring the dock); polls stop
## while hidden (BIBLE.md 16); every badge is word + colour, never colour
## alone (BIBLE.md 17).

const SERVER_BASE := "http://127.0.0.1:8123"
const EVENTS_POLL_SEC := 1.0
const HTTP_TIMEOUT_SEC := 3.0
const DECIDED_MAX := 12         # decided cards kept, newest first

const COL_BG := "#090d12"       # BIBLE.md 5 — the visual language
const COL_PANEL := "#151f29"
const COL_TEXT := "#e2eaf0"
const COL_DIM := "#8394a2"
const COL_CYAN := "#38d6d0"
const COL_GREEN := "#75d69a"
const COL_AMBER := "#f3b65b"
const COL_RED := "#ed6969"

var _events_http: HTTPRequest
var _post_http: HTTPRequest
var _events_busy := false
var _post_busy := false
var _events_timer := EVENTS_POLL_SEC
var _last_event_id := 0

var _armed_id := -1             # the id the SERVER says is pending (/events "pending")
var _awaiting_id := -1          # the id this view relayed and the server accepted
var _pending_cards: Array = []  # open approval_requests, oldest first
var _decided: Array = []        # approval confirmations, newest first
var _online := false

var _status_label: Label
var _relay_label: Label
var _count_label: Label
var _cards_label: RichTextLabel
var _approve_btn: Button
var _deny_btn: Button


func _ready() -> void:
	_build_ui()


## Idempotent: safe to call twice (a headless driver calls it directly,
## because a SceneTree script that quits in _initialize never reaches _ready).
func _build_ui() -> void:
	if _cards_label != null:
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
	title.text = "NUMBAT OS — APPROVALS"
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

	# -- the relay row (the deck's only screen-level POST) -----------------
	var btn_row := HBoxContainer.new()
	btn_row.name = "RelayRow"
	btn_row.add_theme_constant_override("separation", 6)
	vbox.add_child(btn_row)

	_approve_btn = Button.new()
	_approve_btn.name = "ApproveButton"
	_approve_btn.text = "Approve"
	_approve_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_approve_btn.disabled = true
	_approve_btn.tooltip_text = "Relays POST /approval {id, approved: true} — the card flips only when the server's approval event arrives."
	_approve_btn.pressed.connect(_on_approve_pressed)
	btn_row.add_child(_approve_btn)

	_deny_btn = Button.new()
	_deny_btn.name = "DenyButton"
	_deny_btn.text = "Deny"
	_deny_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_deny_btn.disabled = true
	_deny_btn.tooltip_text = "Relays POST /approval {id, approved: false} — the card flips only when the server's approval event arrives."
	_deny_btn.pressed.connect(_on_deny_pressed)
	btn_row.add_child(_deny_btn)

	_relay_label = Label.new()
	_relay_label.name = "RelayNote"
	_relay_label.text = "nothing relayed yet"
	_relay_label.add_theme_color_override("font_color", Color(COL_DIM))
	_relay_label.add_theme_font_size_override("font_size", 12)
	vbox.add_child(_relay_label)

	_count_label = Label.new()
	_count_label.name = "CountLabel"
	_count_label.text = "PENDING 0 · DECIDED 0"
	_count_label.add_theme_color_override("font_color", Color(COL_DIM))
	_count_label.add_theme_font_size_override("font_size", 12)
	vbox.add_child(_count_label)

	# -- the cards ---------------------------------------------------------
	_cards_label = RichTextLabel.new()
	_cards_label.name = "Cards"
	_cards_label.bbcode_enabled = true
	_cards_label.selection_enabled = true
	_cards_label.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_child(_cards_label)

	_events_http = _mk_http()
	_post_http = _mk_http()
	_events_http.request_completed.connect(_on_events_response)
	_post_http.request_completed.connect(_on_approval_response)

	visibility_changed.connect(_on_visibility)
	_render_cards()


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
	_events_timer += delta
	if _events_timer >= EVENTS_POLL_SEC and not _events_busy:
		_events_timer = 0.0
		_poll_events()


func _on_visibility() -> void:
	if visible:
		_events_timer = EVENTS_POLL_SEC   # first frame after (re)showing: poll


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

## Feed a /events response straight in (also the headless smoke's door).
## The pending map is the server's word on which id the gate would accept —
## it arms the relay buttons and everything else is display.
func apply_events_payload(data: Dictionary) -> void:
	var evs = data.get("events", [])
	if typeof(evs) != TYPE_ARRAY:
		evs = []
	for ev in evs:
		_handle_event(ev)
	var pend = data.get("pending", {})
	if typeof(pend) == TYPE_DICTIONARY and not (pend as Dictionary).is_empty():
		_armed_id = int((pend as Dictionary).get("id", -1))
		if not _has_card(_armed_id, _pending_cards):
			_add_pending_card(pend as Dictionary)   # armed but unseen: the map carries the card
	else:
		_armed_id = -1
	_last_event_id = int(data.get("last", _last_event_id))
	_render_cards()
	_refresh_buttons()


func _handle_event(ev) -> void:
	if typeof(ev) != TYPE_DICTIONARY:
		return
	match str(ev.get("type", "")):
		"approval_request":
			_add_pending_card(ev)
		"approval":
			_confirm_approval(ev)


## One open request = one card. Duplicate delivery is ignored (BIBLE.md 12),
## and an id already decided stays decided — history beats a re-feed.
func _add_pending_card(ev: Dictionary) -> void:
	var id := int(ev.get("id", -1))
	if id < 0 or _has_card(id, _pending_cards) or _has_card(id, _decided):
		return
	_pending_cards.append(ev.duplicate())


func _confirm_approval(ev: Dictionary) -> void:
	var id := int(ev.get("id", -1))
	for i in _pending_cards.size():
		var card: Dictionary = _pending_cards[i]
		if int(card.get("id", -2)) != id:
			continue
		_pending_cards.remove_at(i)
		var decided := ev.duplicate()
		for k in ["command", "round", "tier", "p"]:
			if not decided.has(k):
				decided[k] = card.get(k)
		_decided.push_front(decided)
		while _decided.size() > DECIDED_MAX:
			_decided.pop_back()
		if _awaiting_id == id:
			_awaiting_id = -1
		_set_relay_note("id=%d confirmed %s by the server" % [
			id, "APPROVED" if ev.get("approved", false) else "DENIED"], COL_TEXT)
		return
	# no open card for it: decision history from before the view opened
	if not _has_card(id, _decided):
		_decided.push_front(ev.duplicate())
		while _decided.size() > DECIDED_MAX:
			_decided.pop_back()


func _has_card(id: int, cards: Array) -> bool:
	for card in cards:
		if int((card as Dictionary).get("id", -2)) == id:
			return true
	return false


# ------------------------------------------------------------------- relay

## The exact body a click relays — the SPEC-35 §3.1 contract
## (POST /approval {id, approved}); the smoke asserts this shape.
func _approval_payload(id: int, approved: bool) -> Dictionary:
	return {"id": id, "approved": approved}


func _on_approve_pressed() -> void:
	_relay_approval(true)


func _on_deny_pressed() -> void:
	_relay_approval(false)


## The click RELAYS; it never decides (BIBLE.md 9D). One relay in flight at
## a time; buttons are dead with nothing pending (mirroring the dock).
func _relay_approval(approved: bool) -> void:
	if _armed_id < 0:
		_set_relay_note("no pending approval to relay — the gate is idle; nothing sent", COL_DIM)
		return
	if _post_busy:
		_set_relay_note("a relay is already in flight — one gate decision at a time; nothing sent", COL_DIM)
		return
	var err := _post("/approval", _approval_payload(_armed_id, approved))
	if err != OK:
		_set_relay_note("relay rejected (%d) — nothing was approved" % err, COL_RED)
		return
	_awaiting_id = _armed_id
	_set_relay_note("relayed id=%d %s — the card flips when the server's approval event arrives, not on this click" % [
		_awaiting_id, "APPROVE" if approved else "DENY"], COL_CYAN)


## The dock's POST pattern, pointed at the one path this screen may use.
## Returns the transport error (OK when the relay is handed to the seam).
func _post(path: String, payload: Dictionary) -> int:
	if _post_busy:
		return ERR_BUSY
	_post_busy = true
	var err := _post_http.request(SERVER_BASE + path,
		PackedStringArray(["Content-Type: application/json"]),
		HTTPClient.METHOD_POST, JSON.stringify(payload))
	if err != OK:
		_post_busy = false
		_set_online(false, "post rejected (%d)" % err)
	return err


func _on_approval_response(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_post_busy = false
	if result != HTTPRequest.RESULT_SUCCESS:
		_awaiting_id = -1
		_set_relay_note("relay drop (result=%d) — nothing was approved" % result, COL_RED)
	elif response_code == 409:
		_awaiting_id = -1
		_set_relay_note("server REFUSED the relay (409: %s) — the gate moved on; nothing was approved" % [
			_error_detail(body)], COL_RED)
	elif response_code == 200:
		_set_relay_note("server accepted id=%d — the card flips when its approval event arrives" % _awaiting_id, COL_CYAN)
	else:
		_awaiting_id = -1
		_set_relay_note("relay failed (code=%d) — nothing was approved" % response_code, COL_RED)
	_refresh_buttons()


func _error_detail(body: PackedByteArray) -> String:
	var data = JSON.parse_string(body.get_string_from_utf8())
	if typeof(data) == TYPE_DICTIONARY and (data as Dictionary).has("error"):
		return str((data as Dictionary)["error"])
	return "no detail"


func _refresh_buttons() -> void:
	var has_pending := _armed_id >= 0
	_approve_btn.disabled = not has_pending
	_deny_btn.disabled = not has_pending


func _set_relay_note(note: String, color: String) -> void:
	_relay_label.text = note
	_relay_label.add_theme_color_override("font_color", Color(color))


# ---------------------------------------------------------------- rendering

func _render_cards() -> void:
	_cards_label.clear()
	_count_label.text = "PENDING %d · DECIDED %d" % [_pending_cards.size(), _decided.size()]
	if _pending_cards.is_empty() and _decided.is_empty():
		_cards_label.append_text("[color=%s]no approvals yet — nothing proposed, nothing decided[/color]" % COL_DIM)
		return
	if _pending_cards.is_empty():
		_cards_label.append_text("[color=%s]no pending approvals — the gate is idle[/color]\n" % COL_DIM)
	else:
		_cards_label.append_text("[color=%s]awaiting a human decision — a card leaves PENDING only when the server confirms[/color]\n" % COL_AMBER)
		for card in _pending_cards:
			_cards_label.append_text("\n" + _pending_card_text(card))
	if not _decided.is_empty():
		_cards_label.append_text("\n[color=%s]decided (newest first)[/color]\n" % COL_DIM)
		for card in _decided:
			_cards_label.append_text("\n" + _decided_card_text(card))


func _pending_card_text(card: Dictionary) -> String:
	var id := int(card.get("id", -1))
	var head: String
	var evidence: String
	if id == _armed_id:
		head = "[color=%s][b]● PENDING id=%d[/b][/color]  [color=%s]tier=%s · p=%s · round %s[/color]" % [
			COL_AMBER, id, COL_AMBER, str(card.get("tier", "?")),
			str(card.get("p", "?")), str(card.get("round", "?"))]
		evidence = "armed on the server · evidence: approval_request event — Approve/Deny relays it; the click never decides"
	elif id == _awaiting_id:
		head = "[color=%s][b]● PENDING id=%d[/b][/color]  [color=%s]tier=%s · p=%s · round %s[/color]" % [
			COL_AMBER, id, COL_AMBER, str(card.get("tier", "?")),
			str(card.get("p", "?")), str(card.get("round", "?"))]
		evidence = "relayed to the server — accepted; the card flips when its approval event arrives"
	else:
		head = "[color=%s][b]○ STALE id=%d[/b][/color]  [color=%s]tier=%s · p=%s · round %s[/color]" % [
			COL_DIM, id, COL_DIM, str(card.get("tier", "?")),
			str(card.get("p", "?")), str(card.get("round", "?"))]
		evidence = "superseded — not the armed id; the server would refuse it (409)"
	return head + "\n" + _command_line(card) + "\n" + "[color=%s]%s[/color]" % [COL_DIM, evidence]


func _decided_card_text(card: Dictionary) -> String:
	var approved := bool(card.get("approved", false))
	var badge := "APPROVED" if approved else "DENIED"
	var color := COL_GREEN if approved else COL_RED
	var head := "[color=%s][b]● %s id=%d[/b][/color]  [color=%s]round %s · tier %s · p %s[/color]" % [
		color, badge, int(card.get("id", -1)), COL_DIM,
		str(card.get("round", "?")), str(card.get("tier", "-")), str(card.get("p", "-"))]
	var evidence := "evidence: approval event — confirmed %s by the server" % (
		"APPROVED" if approved else "DENIED")
	return head + "\n" + _command_line(card) + "\n" + "[color=%s]%s[/color]" % [COL_DIM, evidence]


## The command is data, not markup: bbcode brackets are escaped (lb/rb) so a
## command that contains "[b]" renders as text. BIBLE.md 5: commands are
## technical values — monospace, with their md5[:8] digest beside them.
func _command_line(card: Dictionary) -> String:
	var cmd := str(card.get("command", ""))
	var digest := cmd.md5_text().substr(0, 8)
	if cmd.is_empty():
		return "[color=%s](no command recorded)[/color]" % COL_DIM
	return "[code]%s[/code]  [color=%s]#%s[/color]" % [
		_bbcode_escape(cmd), COL_DIM, digest]


## One-shot bracket escape. The two passes cannot run naively in either
## order — "[rb]" contains a "[" and "[lb]" contains a "]", so the second
## pass always mangles the tokens the first one introduced — hence the
## private sentinels, which no command line carries.
func _bbcode_escape(s: String) -> String:
	return s.replace("]", "\u0001").replace("[", "\u0002") \
		.replace("\u0001", "[rb]").replace("\u0002", "[lb]")
