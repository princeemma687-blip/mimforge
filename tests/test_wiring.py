"""Stage 3 wiring + panel generators: the schematic and the
panel face are generated from the design and the tier's BOM --
never drawn by hand, so they cannot drift from the machine.

Pins:
- the diagram covers the whole electrical system (power in,
  supply, the monitored-stop chain, limit switches, controller,
  carriage, spool, release actuator, timing sensor) and every
  run connects nodes that exist;
- purchasable nodes take their names from the selected tier's
  BOM lines (a tier switch renames them), and the travel note is
  computed from the design's parameters;
- the panel layout places the template's own control list (the
  same list the generated panel code builds from), inside the
  face, without overlaps, and guarantees a stop control;
- both SVG renderings are self-contained (no external reference
  of any kind) and carry the generated content.
"""

from __future__ import annotations

from mimforge.bom import PartsDB, generate_bom
from mimforge.design import GantryParameters, build_gantry
from mimforge.templates import load_template_data
from mimforge.wiring import (
    build_panel_layout,
    build_wiring_diagram,
    panel_svg,
    wiring_svg,
)

PARAMS = GantryParameters()
DB = PartsDB()


def _bom(tier: str):
    return generate_bom(DB, tier, build_gantry(PARAMS).part_ids)


def _diagram(tier: str = "prototype"):
    return build_wiring_diagram(PARAMS, _bom(tier), db=DB)


# ------------------------------------------------------------------ wiring


def test_diagram_covers_the_whole_electrical_system():
    roles = {node.role for node in _diagram().nodes}
    assert roles == {
        "power_inlet",
        "psu",
        "estop",
        "limits",
        "controller",
        "carriage",
        "spool",
        "release",
        "sensor",
        "robot_battery",
        "robot_controller",
        "robot_actuators",
        "robot_chest",
    }


def test_every_run_connects_existing_nodes():
    diagram = _diagram()
    roles = {node.role for node in diagram.nodes}
    assert diagram.runs, "the schematic must wire something"
    for run in diagram.runs:
        assert run.from_role in roles
        assert run.to_role in roles
        assert run.kind in ("power", "safety", "signal", "mechanical")
    # The safety story is wired, not just drawn: a safety run
    # lands on the controller from the stop panel.
    assert any(
        run.kind == "safety" and run.to_role == "controller"
        for run in diagram.runs
    )


def test_node_names_come_from_the_tier_bom():
    proto = _diagram("prototype")
    industrial = _diagram("industrial")
    assert proto.node("release").detail == "Release servo, SG90-class"
    assert industrial.node("release").detail == "Release, encoded motor"
    assert proto.node("controller").detail != industrial.node(
        "controller"
    ).detail
    assert proto.node("sensor").detail == "Timing camera, USB webcam"


def test_travel_note_is_computed_from_the_design():
    wide = GantryParameters(span_mm=800.0)
    diagram = build_wiring_diagram(wide, _bom("prototype"), db=DB)
    # 800 span - 2 x 40 section - 120 carriage = 600 mm of travel.
    assert any("600 mm" in note for note in diagram.notes)
    default = _diagram()
    # 600 span - 2 x 40 section - 120 carriage = 400 mm of travel.
    assert any("400 mm" in note for note in default.notes)


def test_wiring_svg_is_self_contained_and_labelled():
    svg = wiring_svg(_diagram())
    assert "http" not in svg  # no external reference of any kind
    assert "CONTROLLER" in svg
    assert "E-STOP PANEL" in svg
    assert "monitored stop" in svg


# ------------------------------------------------------------------- panel


def _assert_inside_and_disjoint(layout):
    for control in layout.controls:
        assert control.x >= 0 and control.y >= 0
        assert control.x + control.w <= layout.width_mm
        assert control.y + control.h <= layout.height_mm
    rects = [
        (c.x, c.y, c.x + c.w, c.y + c.h) for c in layout.controls
    ]
    for i, a in enumerate(rects):
        for b in rects[i + 1 :]:
            overlap = (
                a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
            )
            assert not overlap, f"panel controls overlap: {a} vs {b}"


def test_panel_layout_places_the_templates_own_controls():
    layout = build_panel_layout(load_template_data("pendulum"))
    kinds = {control.kind for control in layout.controls}
    # The template's list: selector, release button, live readout,
    # readings table, graph, stop.
    assert {"selector", "button", "readout", "table", "graph", "estop"} <= kinds
    _assert_inside_and_disjoint(layout)
    stop = next(c for c in layout.controls if c.kind == "estop")
    assert stop.shape == "round"
    # The stop sits at the top-right corner of the face.
    assert stop.x + stop.w >= layout.width_mm - 12
    assert stop.y <= 40


def test_panel_layout_guarantees_a_stop():
    layout = build_panel_layout({})
    assert any(c.kind == "estop" for c in layout.controls)
    _assert_inside_and_disjoint(layout)
    layout = build_panel_layout({"control_panel": ["release", "graph"]})
    assert any(c.kind == "estop" for c in layout.controls)
    _assert_inside_and_disjoint(layout)


def test_panel_svg_is_self_contained_and_dimensioned():
    svg = panel_svg(build_panel_layout(load_template_data("pendulum")))
    assert "http" not in svg
    assert "CONTROL PANEL" in svg
    assert "320 mm" in svg
    assert "E-STOP" in svg


# ------------------------------------------------- gap 2: practical nodes

_TITRATION_TEMPLATE = {
    "practical": {"title": "Titration"},
    "machine_design_hint": {
        "description": "Gantry carriage carries the burette over "
                       "the flask station; a servo gate works the "
                       "burette tap (run, trickle, single drop); "
                       "an optical scale reads the meniscus; the "
                       "flask sits on the swirl station at the "
                       "working point.",
        "control_panel": ["burette valve control", "endpoint camera",
                          "readings table", "stop"],
    },
}

_ELECTROLYSIS_TEMPLATE = {
    "practical": {"title": "Electrolysis"},
    "machine_design_hint": {
        "description": "Gantry carriage lowers the cathode into "
                       "the cell on its clamp and holds it at the "
                       "working point for the timed run; the "
                       "controller holds the current steady and "
                       "times the run under the safety cap.",
        "control_panel": ["current control", "run timer",
                          "readings table", "stop"],
    },
}


def _labels(diagram):
    return [node.label for node in diagram.nodes]


def _roles(diagram):
    return {node.role for node in diagram.nodes}


def test_titration_wiring_shows_the_burette_not_a_spool():
    # The old fault: a titration bench wired with a spool drum,
    # a release servo and a timing sensor.
    diagram = build_wiring_diagram(
        PARAMS, _bom("prototype"), db=DB,
        template_data=_TITRATION_TEMPLATE, end_effector="servo_gate",
    )
    labels = " | ".join(_labels(diagram))
    assert "BURETTE SERVO GATE" in labels
    assert "ENDPOINT CAMERA" in labels
    assert "SWIRL STATION" in labels
    for wrong in ("SPOOL DRUM", "RELEASE ACTUATOR", "TIMING SENSOR"):
        assert wrong not in labels
    assert _roles(diagram) == {
        "power_inlet", "psu", "estop", "limits", "controller",
        "carriage", "burette_gate", "endpoint_camera", "swirl_station",
        "robot_battery", "robot_controller", "robot_actuators",
        "robot_chest",
    }
    for run in diagram.runs:
        assert run.from_role in _roles(diagram)
        assert run.to_role in _roles(diagram)


def test_electrolysis_wiring_shows_the_dc_supply_not_a_spool():
    diagram = build_wiring_diagram(
        PARAMS, _bom("prototype"), db=DB,
        template_data=_ELECTROLYSIS_TEMPLATE, end_effector="clamp",
    )
    labels = " | ".join(_labels(diagram))
    assert "DC POWER SUPPLY" in labels
    assert "CURRENT CONTROL" in labels
    for wrong in ("SPOOL DRUM", "RELEASE ACTUATOR", "TIMING SENSOR"):
        assert wrong not in labels
    assert "dc_supply" in _roles(diagram)
    assert "current_control" in _roles(diagram)
    for run in diagram.runs:
        assert run.from_role in _roles(diagram)
        assert run.to_role in _roles(diagram)


def test_spool_machine_keeps_the_spool_set():
    # A template with no practical hardware of its own -- and
    # the spool default end effector -- wires exactly as before.
    diagram = build_wiring_diagram(
        PARAMS, _bom("prototype"), db=DB,
        template_data=load_template_data("pendulum"),
    )
    assert _roles(diagram) == {
        "power_inlet", "psu", "estop", "limits", "controller",
        "carriage", "spool", "release", "sensor",
        "robot_battery", "robot_controller", "robot_actuators",
        "robot_chest",
    }
    assert len(diagram.nodes) == 13
    assert len(diagram.runs) == 14


def test_practical_wiring_svg_is_self_contained():
    diagram = build_wiring_diagram(
        PARAMS, _bom("prototype"), db=DB,
        template_data=_TITRATION_TEMPLATE, end_effector="servo_gate",
    )
    svg = wiring_svg(diagram)
    assert "BURETTE SERVO GATE" in svg
    assert "http://" not in svg and "https://" not in svg


# ------------------------------------- density / optics / generated

from mimforge.bom import generate_bom_for_template  # noqa: E402
from mimforge.design import build_gantry as _build_gantry  # noqa: E402


def _template_diagram(name, end_effector):
    data = load_template_data(name)
    ids = _build_gantry(
        PARAMS, end_effector=end_effector,
        include_suspended_load=False,
    ).part_ids
    bom = generate_bom_for_template(
        DB, "prototype", ids, data, include_robot=True
    )
    return build_wiring_diagram(
        PARAMS, bom, db=DB, template_data=data,
        end_effector=end_effector,
    )


def test_density_wiring_shows_lowering_balance_and_camera():
    diagram = _template_diagram("density", "clamp")
    assert _roles(diagram) == {
        "power_inlet", "psu", "estop", "limits", "controller",
        "carriage", "lowering_carriage", "balance_reader",
        "camera",
        "robot_battery", "robot_controller", "robot_actuators",
        "robot_chest",
    }
    labels = " | ".join(_labels(diagram))
    assert "LOWERING CARRIAGE" in labels
    assert "BALANCE READER" in labels
    assert "CAMERA" in labels
    for wrong in ("SPOOL DRUM", "RELEASE ACTUATOR", "TIMING SENSOR"):
        assert wrong not in labels
    for run in diagram.runs:
        assert run.from_role in _roles(diagram)
        assert run.to_role in _roles(diagram)


def test_optics_wiring_shows_pin_carriage_and_overhead_camera():
    diagram = _template_diagram("optics", "two_prong_gripper")
    assert _roles(diagram) == {
        "power_inlet", "psu", "estop", "limits", "controller",
        "carriage", "pin_placement_carriage", "overhead_camera",
        "robot_battery", "robot_controller", "robot_actuators",
        "robot_chest",
    }
    labels = " | ".join(_labels(diagram))
    assert "PIN-PLACEMENT CARRIAGE" in labels
    assert "OVERHEAD CAMERA" in labels
    for wrong in ("SPOOL DRUM", "RELEASE ACTUATOR", "TIMING SENSOR"):
        assert wrong not in labels
    for run in diagram.runs:
        assert run.from_role in _roles(diagram)
        assert run.to_role in _roles(diagram)


def test_generated_wiring_shows_catalogue_effector_not_spool():
    # The generated node comes from the hint's catalogue
    # effector (and modules in its detail); no spool set is
    # invented for a mass-hanger generated machine, and an
    # effector outside the catalogue gets no node at all.
    data = {
        "template_id": "generated-widget-1",
        "generated_practical": {"label": "generated"},
        "practical": {
            "title": "Widget practical",
            "apparatus": [{"name": "mystery widget", "quantity": 1}],
        },
        "machine_design_hint": {
            "description": "Standard bench gantry configured "
                           "for a generated practical.",
            "end_effector": "mass_hanger",
            "end_effector_source": "design",
            "modules": ["carriage", "optical_scale"],
            "control_panel": ["run step", "stop"],
        },
    }
    ids = _build_gantry(
        PARAMS, include_suspended_load=False
    ).part_ids
    bom = generate_bom_for_template(
        DB, "prototype", ids, data, include_robot=True
    )
    diagram = build_wiring_diagram(
        PARAMS, bom, db=DB, template_data=data,
        end_effector="mass_hanger",
    )
    assert "end_effector" in _roles(diagram)
    node = diagram.node("end_effector")
    assert node.label == "MASS HANGER"
    assert "optical_scale" in node.detail
    labels = " | ".join(_labels(diagram))
    for wrong in ("SPOOL DRUM", "RELEASE ACTUATOR", "TIMING SENSOR"):
        assert wrong not in labels
    for run in diagram.runs:
        assert run.from_role in _roles(diagram)
        assert run.to_role in _roles(diagram)

    data["machine_design_hint"]["end_effector"] = "laser gripper"
    data["machine_design_hint"]["modules"] = ["carriage"]
    diagram = build_wiring_diagram(
        PARAMS, bom, db=DB, template_data=data,
        end_effector="laser gripper",
    )
    assert "end_effector" not in _roles(diagram)
    assert "spool" not in _roles(diagram)


def test_density_optics_generated_panel_kinds():
    # Action controls are buttons and readings/views are
    # readouts on the drawn panel, not plain labels.
    density = {
        c.label: c.kind
        for c in build_panel_layout(load_template_data("density")).controls
    }
    assert density["SOLID SELECTOR"] == "selector"
    assert density["WEIGH IN AIR"] == "button"
    assert density["LOWER INTO WATER"] == "button"
    assert density["LOWER INTO LIQUID L"] == "button"
    assert density["BALANCE READING"] == "readout"
    optics = {
        c.label: c.kind
        for c in build_panel_layout(load_template_data("optics")).controls
    }
    assert optics["PLACE PINS"] == "button"
    assert optics["CAMERA VIEW"] == "readout"
    generated = {
        c.label: c.kind
        for c in build_panel_layout({
            "practical": {"title": "Generated"},
            "machine_design_hint": {
                "control_panel": [
                    "run step", "next step", "readings table",
                    "teacher confirm", "stop",
                ],
            },
        }).controls
    }
    assert generated["RUN STEP"] == "button"
    assert generated["NEXT STEP"] == "button"
    assert generated["TEACHER CONFIRM"] == "button"
    for name in ("density", "optics"):
        _assert_inside_and_disjoint(
            build_panel_layout(load_template_data(name))
        )


# ------------------------------------- robot band + labels (Fix B)


def test_robot_band_wires_battery_controller_servos_and_chest():
    # The robot's own wiring is a band below the bench
    # schematic, on every diagram: battery -> on-board
    # controller -> servos + chest panel, charged from the
    # bench supply, and the E-stop breaks the servo enable.
    diagram = _diagram()
    band = {node.role: node for node in diagram.nodes}
    assert band["robot_battery"].label == "ROBOT BATTERY"
    assert band["robot_controller"].label == "ROBOT CONTROLLER"
    assert band["robot_actuators"].label == "ARM + DRIVE SERVOS"
    assert band["robot_chest"].label == "CHEST PANEL"
    assert all(node.y >= 70.0 for role, node in band.items()
               if role.startswith("robot_"))
    runs = {
        (run.from_role, run.to_role): run for run in diagram.runs
    }
    assert ("psu", "robot_battery") in runs
    assert ("robot_battery", "robot_controller") in runs
    assert runs[("estop", "robot_controller")].kind == "safety"
    assert ("robot_controller", "robot_actuators") in runs
    assert ("robot_controller", "robot_chest") in runs
    # The battery detail names the tier's own robot BOM line.
    assert "12 V 7 Ah" in band["robot_battery"].detail
    # The stabiliser pads carry no wiring and get no node.
    assert not any("pad" in role for role in band)


def test_robot_band_bom_names_follow_the_tier():
    # A BOM built with the robot names the tier's own robot
    # BOM line; a gantry-only BOM keeps the design's plain
    # words. (Robot assembly names do not vary by tier the
    # way gantry lines do -- only their prices do -- so the
    # check is the line name, not a tier difference.)
    from mimforge.bom import generate_bom_for_template

    data = load_template_data("density")
    ids = _build_gantry(
        PARAMS, end_effector="clamp",
        include_suspended_load=False,
    ).part_ids
    bom = generate_bom_for_template(
        DB, "prototype", ids, data, include_robot=True
    )
    diagram = build_wiring_diagram(
        PARAMS, bom, db=DB, template_data=data,
        end_effector="clamp",
    )
    assert diagram.node("robot_battery").detail == (
        "Robot battery — 12 V 7 Ah sealed lead-acid"
    )
    assert diagram.node("robot_actuators").detail == (
        "Robot actuators — four joint servos, two drive motors"
    )
    gantry_only = _diagram("prototype")
    assert gantry_only.node("robot_battery").detail == (
        "12 V 7 Ah sealed lead-acid"
    )


def test_wiring_svg_draws_the_robot_band_and_keeps_full_details():
    svg = wiring_svg(_diagram())
    assert "ROBOT — ON-BOARD WIRING" in svg
    assert "ROBOT BATTERY" in svg
    assert "ARM + DRIVE SERVOS" in svg
    # The canvas grew past the old fixed 70 units: the SVG
    # height covers the band (88 units) plus the notes.
    height = float(svg.split('height="')[1].split('"')[0])
    assert height > 88.0 * 920.0 / 100.0
    # A truncated detail's full text survives in the notes
    # under the drawing.
    assert "current-limited, short-circuit cut-off" in svg


def test_wiring_run_labels_are_short():
    diagram = _diagram()
    for run in diagram.runs:
        assert len(run.label) <= 20, run.label


def test_panel_selector_lists_real_options_and_default():
    layout = build_panel_layout(load_template_data("density"))
    selector = next(
        c for c in layout.controls if c.kind == "selector"
    )
    assert selector.options == (
        "S1", "S2", "S3 (slotted mass)", "S4", "S5"
    )
    svg = panel_svg(layout)
    assert "[S1]" in svg
    assert "S5" in svg


def test_panel_readout_shows_sample_value_with_unit():
    density = build_panel_layout(load_template_data("density"))
    reading = next(
        c for c in density.controls if c.label == "BALANCE READING"
    )
    assert reading.detail == "2.6 N"
    hooke = build_panel_layout(load_template_data("hooke"))
    extension = next(
        c for c in hooke.controls if c.label == "EXTENSION READING"
    )
    assert extension.detail == "3.9 cm"
    pendulum = build_panel_layout(load_template_data("pendulum"))
    live = next(
        c for c in pendulum.controls if c.kind == "readout"
    )
    assert live.detail == "Count: 0 · Time: 0.0 s"


def test_panel_table_carries_headers_and_sample_rows():
    layout = build_panel_layout(load_template_data("optics"))
    table = next(c for c in layout.controls if c.kind == "table")
    assert "angle of incidence i" in table.options
    assert "angle of refraction r" in table.options
    assert "20" in table.detail and "13" in table.detail
    svg = panel_svg(layout)
    assert "angle of incidence i" in svg
    assert "polyline" in svg  # the graph plots i against r


def test_panel_graph_plots_numeric_columns_only():
    density = build_panel_layout(load_template_data("density"))
    graph = next(c for c in density.controls if c.kind == "graph")
    # Density's first column is the solid name, not numeric:
    # axes are drawn, no line is invented.
    assert graph.detail == "solid · weight in air, W_a"
    assert graph.points == ()
    optics = build_panel_layout(load_template_data("optics"))
    graph = next(c for c in optics.controls if c.kind == "graph")
    assert graph.detail == "angle of incidence i · angle of refraction r"
    assert len(graph.points) >= 2
    assert all(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0
               for x, y in graph.points)
