# Numbat OS — The Godot Interface Engineering Bible

*Owner-relayed implementation spec (consult), 2026-12-14. The build bible
for the Numbat Control Deck (see ../jev-unix/VISION-8-CONTROL-DECK.md for
the screen architecture; this document is the HOW).*

Building a living command environment with Godot 4: Control nodes,
animation, shaders, procedural graphics and interaction.

The objective is not a chatbot dashboard. It is an **operational
environment**: agents move through the system, missions evolve, decisions
ripple across the interface, the ledger becomes navigable history, and the
operator zooms from the entire fleet down to an individual decision.

**The central rule: every animation must represent something meaningful.**
Don't animate everything constantly — make important state transitions
visible.

## 1. Technology stack (Godot 4.x primary)

| Technology          | What it does                                  |
| ------------------- | --------------------------------------------- |
| `Control`           | Interface layout and interaction              |
| `Container`         | Responsive layout                             |
| `Tween`             | Runtime animation                             |
| `AnimationPlayer`   | Reusable authored animations                  |
| `AnimationTree`     | Complex animation state blending              |
| `CanvasItem`        | 2D rendering and visual properties            |
| `CanvasLayer`       | Independent interface layers                  |
| `ShaderMaterial`    | Glow, distortion, scanning and effects        |
| `SubViewport`       | Embedded independent render scenes            |
| `Node2D`            | Procedural 2D visualisation                   |
| `Line2D`            | Network connections and paths                 |
| `GPUParticles2D`    | Particle effects                              |
| `Camera2D`          | Pan and zoom through large operational worlds |
| `Node3D`            | Spatial system visualisation                  |
| `AudioStreamPlayer` | Sound design                                  |

## 2. UI architecture — one responsibility per scene

```
NumbatDeck/
├── project.godot
├── themes/NumbatTheme.tres
├── scenes/
│   ├── boot/ (BootScreen, LoadingSequence)
│   ├── shell/ (MainConsole, TopBar, NavigationRail, Inspector, EventStream)
│   ├── fleet/ (FleetView, AgentCard, AgentDetail, AgentNode)
│   ├── missions/ (MissionView, MissionCard, TaskGraph)
│   ├── authority/ (AuthorityView, ApprovalCard, RiskIndicator)
│   ├── ledger/ (LedgerView, LedgerEvent, Timeline)
│   ├── world/ (NetworkWorld, NodeVisual, ConnectionVisual)
│   └── components/ (NButton, NPanel, NBadge, NProgress, NTooltip, NModal)
├── scripts/ (app_state, ui_router, animation_manager, event_adapter, api_client)
└── shaders/ (scanline, glow, hologram, noise)
```

Each scene has one responsibility. `AgentCard.tscn` doesn't know how
Telegram works — it receives agent state and renders it. The authority
kernel remains outside the UI.

## 3. Tween — runtime animation

Animate: position, rotation, scale, modulate colour, transparency, size,
custom shader parameters, camera zoom, audio volume, procedural values.

**The fundamental pattern** (event-driven pop-in):

```gdscript
extends Control

var active_tween: Tween

func animate_open() -> void:
    if active_tween and active_tween.is_running():
        active_tween.kill()

    scale = Vector2(0.94, 0.94)
    modulate.a = 0.0

    active_tween = create_tween()
    active_tween.set_parallel(true)

    active_tween.tween_property(
        self, "scale", Vector2.ONE, 0.32
    ).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)

    active_tween.tween_property(self, "modulate:a", 1.0, 0.22)
```

**The animation language** (design vocabulary, shared by every component):

| Animation        | Duration   | Purpose             |
| ---------------- | ---------- | ------------------- |
| Micro response   | 0.08–0.14s | Button feedback     |
| Quick transition | 0.16–0.24s | Tabs and controls   |
| Panel transition | 0.25–0.40s | Opening panels      |
| Major transition | 0.45–0.70s | Screen changes      |
| Ambient motion   | 2–8s       | Background movement |

Easing: TRANS_SINE soft/natural · TRANS_CUBIC confident · TRANS_BACK
slight overshoot · TRANS_EXPO rapid accel/decel · TRANS_ELASTIC springy
(sparingly) · TRANS_BOUNCE physical. **Interface objects should feel like
they have weight — not everything moves at the same speed.**

**The reusable animation manager:**

```gdscript
extends Node
class_name NumbatMotion

const QUICK := 0.14
const NORMAL := 0.28
const SLOW := 0.48

static func fade_in(node: CanvasItem, duration := NORMAL) -> Tween:
    node.modulate.a = 0.0
    var tween := node.create_tween()
    tween.tween_property(node, "modulate:a", 1.0, duration) \
        .set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_OUT)
    return tween

static func fade_out(node: CanvasItem, duration := QUICK) -> Tween:
    var tween := node.create_tween()
    tween.tween_property(node, "modulate:a", 0.0, duration) \
        .set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_IN)
    return tween

static func pop_in(node: Control) -> Tween:
    node.scale = Vector2(0.92, 0.92)
    node.pivot_offset = node.size / 2.0
    var tween := node.create_tween()
    tween.tween_property(node, "scale", Vector2.ONE, NORMAL) \
        .set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
    return tween
```

## 4. Components — interactive, consistent

**Buttons**: resting / hover / pressed / disabled / loading / success /
rejected states. Scale feedback via tweens (hover 1.035, press 0.97).
**The click handler submits a request to the API and waits for the
authority response — the animation is feedback, not permission.**

**Panels**: animated border highlights, expanding headers, sliding
inspectors, collapsible sections, hover depth, status indicators, live
data changes (PanelContainer + StyleBoxFlat + animated overlay).

**Notifications**: enter from the edge → expand → display event type →
short explanation → allow inspection → exit smoothly. A mission completion
should feel different from a failed authority check.

## 5. The visual language

| Purpose              | Colour    |
| -------------------- | --------- |
| Main background      | `#090D12` |
| Secondary background | `#101820` |
| Panel background     | `#151F29` |
| Primary text         | `#E2EAF0` |
| Secondary text       | `#8394A2` |
| Active cyan          | `#38D6D0` |
| Operational green    | `#75D69A` |
| Warning amber        | `#F3B65B` |
| Denied red           | `#ED6969` |
| Muted blue           | `#648DB7` |

Semantic colour: cyan = information/activity · green = verified success ·
amber = warning/uncertain/pending · red = denied/failed/dangerous · grey =
inactive. **Don't make everything glow — glow is reserved for meaningful
active states.**

Typography: readable sans-serif for interface text; monospaced for IDs,
hashes, timestamps, model names, technical values. Type scale: 26-32 title
/ 18-22 section / 14-16 panel / 13-15 body / 10-12 technical+ledger.

## 6. Shaders — the visual instrument

| Effect               | Application                    |
| -------------------- | ------------------------------ |
| Scanline             | Background display             |
| Animated grid        | Network environment            |
| Fresnel glow         | Active node                    |
| Noise distortion     | Unstable/disconnected state    |
| Holographic flicker  | Projection elements            |
| Radial pulse         | New event                      |
| Dissolve             | Removing/retiring elements     |
| Progress sweep       | Mission completion             |
| Chromatic separation | Rare warning effects           |

Scanline example (ColorRect + ShaderMaterial):

```glsl
shader_type canvas_item;

uniform vec4 line_color : source_color = vec4(0.2, 0.85, 0.8, 0.12);
uniform float line_spacing = 4.0;
uniform float speed = 35.0;
uniform float intensity = 1.0;

void fragment() {
    vec4 base = texture(TEXTURE, UV);
    float scan = sin((FRAGCOORD.y + TIME * speed) * line_spacing);
    float line = smoothstep(0.85, 1.0, scan);
    COLOR = base;
    COLOR.rgb += line_color.rgb * line * intensity;
}
```

Glowing node (pulse):

```glsl
shader_type canvas_item;
uniform vec4 glow_color : source_color = vec4(0.2, 0.9, 0.8, 1.0);
uniform float pulse_speed = 2.0;
uniform float pulse_strength = 0.3;

void fragment() {
    vec4 tex = texture(TEXTURE, UV);
    float pulse = 1.0 + sin(TIME * pulse_speed) * pulse_strength;
    COLOR = tex;
    COLOR.rgb *= glow_color.rgb * pulse;
}
```

## 7. Procedural graphics — draw the system, don't picture it

The network world drawn dynamically: central kernel · worker nodes ·
agents connected to missions · active decision paths · Telegram as an
external gateway · ledger events flowing into history.

```gdscript
extends Node2D
class_name NetworkConnection

@export var line_color := Color("#38D6D0")
@export var line_width := 2.0
var start_point := Vector2.ZERO
var end_point := Vector2.ZERO
var activity := 0.0

func _process(delta: float) -> void:
    activity = move_toward(activity, 1.0, delta * 0.7)
    queue_redraw()

func _draw() -> void:
    draw_line(start_point, end_point, line_color, line_width, true)
    var pulse_position := fposmod(Time.get_ticks_msec() / 1000.0 * 0.45, 1.0)
    draw_circle(start_point.lerp(end_point, pulse_position), 3.0, Color.WHITE)
```

Grow into: Bézier connections · animated packets · directional arrows ·
selection highlighting · zoom-dependent detail · distance-faded labels ·
clickable nodes · drag-to-reposition · live topology. For large graphs:
central renderer, spatial partitioning, visibility culling.

## 8. The navigable operational world

Operational zoom = changing the LEVEL OF INFORMATION, not camera distance:

NUMBAT (entire OS) → Node (machine) → Fleet (agent identities) → Mission
(objective/tasks) → Authority (permissions/decisions) → Individual decision
(proposal → gate → action → outcome) → Evidence ledger.

Navigate: fleet → worker node → agent → runtime → task → decision → gate
result → action → ledger. **Feel like navigating a world, not opening
eight settings screens.**

## 9. Screens

A. **System overview** — state, nodes, agents, missions, approvals,
resources, recent ledger; the operational MAP at centre, not a statistics
wall.
B. **Agent fleet** — cards with persistent identity, current runtime,
model, mission, capabilities, resources, recent performance, state;
animated transitions on start/stop/blocked/complete. Identity ≠ runtime —
the interface makes that obvious.
C. **Mission control** — interactive task graphs: waiting/assigned/
running/review/blocked/completed/failed states, dependency connections,
completion animating into downstream tasks.
D. **Authority control** — visually distinct: pending requests, risk
classification, decision probabilities, gate results, human escalation,
capability scope, approval expiry, evidence references. **An approval
button must never imply the approval succeeded before the server confirms.**
E. **Ledger explorer** — timeline, filtering, decision inspection,
hash-chain verification state, mission replay, agent history, outcome
comparisons. Select an event and reconstruct the interface as it existed
at that point.
F. **Node topology** — connectivity, CPU/RAM/GPU, model servers, runtimes,
queues, network health, offline workers.

## 10. Animation recipes

1. **Agent heartbeat** — soft ring expands/fades around an active agent;
   pulse interval reflects heartbeat, never substitutes for a health check.
2. **Decision propagation** — light packet travels agent → gate → ledger;
   direction = actual event flow.
3. **Mission scan** — radial sweep over the task graph; dependencies
   appear progressively.
4. **Inspector transition** — inspector slides in, central world shifts.
5. **Authority rejection** — brief amber/red border pulse then persistent
   denied state (no unpleasant flashing).
6. **Ledger commit** — new event appears, receives its identifier, joins
   the visible chain after confirmation.

## 11. Tween orchestration

```gdscript
func open_agent_inspector(inspector: Control, backdrop: ColorRect,
                          main_view: Control) -> void:
    inspector.visible = true
    inspector.position.x = inspector.get_parent().size.x
    inspector.modulate.a = 0.0
    backdrop.visible = true
    backdrop.modulate.a = 0.0

    var tween := create_tween()
    tween.set_parallel(true)
    tween.tween_property(backdrop, "modulate:a", 0.45, 0.25)
    tween.tween_property(inspector, "position:x",
        inspector.get_parent().size.x - inspector.size.x,
        0.35).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
    tween.tween_property(inspector, "modulate:a", 1.0, 0.25)
    tween.tween_property(main_view, "scale", Vector2(0.985, 0.985), 0.35)
```

Use `chain()` for sequences, `parallel()` for groups. Never create a new
Tween per frame for continuously running effects — use a shader,
`_process()` or a persistent animation.

## 12. React to real Numbat events — Godot is not the source of truth

Subscribe to Numbat events, render the resulting state:

```gdscript
func handle_event(event: Dictionary) -> void:
    match event.get("event_type", ""):
        "agent.runtime.started": show_agent_started(event)
        "agent.task.completed": animate_task_completed(event)
        "decision.escalated": show_authority_escalation(event)
        "decision.denied": animate_denial(event)
        "ledger.event.committed": add_ledger_entry(event)
        "node.disconnected": show_node_offline(event)
```

Cope with: reordered messages · duplicate delivery · missed events ·
reconnection · stale data · snapshot refreshes. **Design: current-state
snapshot + live event stream applied in sequence.** Event ID + ledger
reference available in the inspector for traceability.

## 13. Other superpowers

3D environments (spatial node topology, rotate/inspect clusters) ·
GPUParticles2D/3D (ambient particles, signal bursts, event flows) · custom
visualisation (live graphs, probability distributions, resource curves,
decision scores) · custom drawing (draw_arc/circle/polyline/string for
meters, rings, maps — no artwork imports) · SubViewport (miniature
topology inside an inspector) · spatial audio (clicks, activation,
completion — reinforce meaning, never noise).

## 14. Interaction beyond buttons

Click select · double-click deeper inspection · drag move graph node ·
scroll zoom the map · right-click context actions · hover quick technical
info · keyboard shortcuts · search any object · **command palette**
(`fleet` · `mission 82` · `agent research_04` · `ledger latest` ·
`authority pending` · `node lappy` — navigation and read-only inspection
first; state-changing commands still require the normal authority process) ·
drag selection · timeline scrubbing.

## 15. Time travel — the killer feature

A timeline at the bottom: move backward through history · inspect the
fleet at a moment · see which agents ran · reconstruct mission progress ·
examine a decision and its original evidence · compare expected vs actual ·
replay visually. **Live mode** = current state · **Replay mode** =
reconstructed historical state (read-only) · **Simulation mode** =
hypothetical state (isolated, never sends live commands). The three modes
must be visually unmistakable.

## 16. Performance

1. Containers for layout; avoid deep nesting in high-frequency views.
2. Pool reusable agent cards and notifications.
3. One network renderer for many connections.
4. Update visual metrics at sensible frequency, not every frame.
5. Shaders for ambient effects, not hundreds of scripts.
6. Stop animations for off-screen components.
7. Visibility culling for large maps.
8. Lower detail when zoomed out.
9. Avoid full-screen blur/glow.
10. Profile with Godot's built-in profiler.

**Three levels of representation**: fleet overview (aggregated counts and
clusters) · cluster view (identities and task states) · agent inspection
(full runtime/decision/evidence).

## 17. Accessibility and operator ergonomics

Adjustable animation intensity · reduced-motion mode · clear keyboard
focus · high-contrast mode · text scaling · consistent status icons+text ·
never colour-only status · clear confirmation for consequential actions ·
persistent error/denial records · a way to pause decorative animation. **A
control interface is not a game HUD — it must remain usable during long
sessions.**

## 18. Build sequence

1. **Visual foundation** — theme, typography, palette, layout,
   navigation, reusable panels/buttons, animation manager.
2. **Motion system** — Tween presets, panel transitions, button
   interactions, notifications, loading states, status transitions.
3. **Operational overview** — fleet cards, system status, node health,
   mission counters, live event stream.
4. **Procedural world** — network renderer, agent nodes, connection
   paths, animated packets, selection, camera navigation.
5. **Mission and authority** — task graphs, risk indicators, decision
   inspection, approval workflow, capability views.
6. **Ledger explorer** — historical timeline, event inspection,
   hash-chain verification display, replay.
7. **Live integration** — Numbat API, WebSocket events, snapshot
   synchronisation, reconnect handling, command submission.
8. **Advanced environment** — 3D topology, multiple viewports,
   simulation, visual comparisons, sound, operator customisation.

**Five operating environments**: WORLD · FLEET · MISSIONS · AUTHORITY ·
TIME. The same object is recognisable wherever it appears — an agent
selected in WORLD is the same agent in FLEET, followed through MISSIONS,
examined in TIME. Consistency beats any individual animation.

## 19. The strongest recommendation: the UI Laboratory

**Before the complete interface, build `UI_Laboratory.tscn`** — every
reusable component and its states: 12 button variants · 6 panel types · 8
status indicators · 5 notification styles · 6 progress indicators · 4
animated graphs · 4 radial meters · 5 modal types · 3 timeline styles · 3
network node types · 10 animation demonstrations · 6 shader effects — each
in normal/hover/active/disabled/warning/error states.

The visual development environment for Numbat Deck: new screens get built
by assembling known, tested pieces.

## The final thought

Godot makes Numbat visible at multiple scales: a distributed system one
moment, one agent's mission the next, a decision through the gate, its
outcome arriving, the evidence in the ledger.

**The interface should make the invisible machinery of Numbat
understandable.** The UI Laboratory is the first deliverable — the
reusable library from which the entire operating environment grows.
