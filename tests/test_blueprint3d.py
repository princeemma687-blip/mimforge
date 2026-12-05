"""Blueprint 3D scene-spec tests (Wave 1-A).

The blueprint document's interactive 3D view is generated from
the design's actual dimensions: these tests pin the scene spec
to the parameters (a non-default design must produce its own
scene, exactly), prove no dimension is hard-coded (changing a
parameter changes the spec), and pin the inlined Three.js /
OrbitControls payloads to the build recorded in docs/SBOM.md
(REVISION measured with Node, the same way it was recorded).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from mimforge.blueprint3d import (
    THREE_REVISION,
    scene_spec_from_params,
    three_js_assets,
)
from mimforge.design import GantryParameters

PARAMS = GantryParameters(
    span_mm=800.0,
    height_mm=1300.0,
    section_mm=50.0,
    base_depth_mm=360.0,
    foot_height_mm=24.0,
    carriage_width_mm=140.0,
    carriage_height_mm=70.0,
    spool_radius_mm=30.0,
    spool_length_mm=80.0,
    carriage_x_mm=120.0,
    suspension_range_mm=(600.0, 1100.0),
)


def _part(spec: dict, name: str) -> dict:
    for part in spec["parts"]:
        if part["name"] == name:
            return part
    raise AssertionError(f"no part named {name!r}")


# ------------------------------------------------------------ geometry


def test_spec_matches_nondefault_params_exactly():
    spec = scene_spec_from_params(PARAMS)
    left = _part(spec, "Upright, left")
    right = _part(spec, "Upright, right")
    # Upright centres are inset half a section from the outer
    # faces: centre separation is span - section, and the outer
    # faces are exactly one span apart.
    assert right["position_mm"][0] - left["position_mm"][0] == (
        PARAMS.span_mm - PARAMS.section_mm
    )
    outer = (right["position_mm"][0] + PARAMS.section_mm / 2) - (
        left["position_mm"][0] - PARAMS.section_mm / 2
    )
    assert outer == PARAMS.span_mm
    # Upright height and section come straight from the params,
    # centred at half height.
    for upright in (left, right):
        assert upright["size_mm"] == [
            PARAMS.section_mm,
            PARAMS.section_mm,
            PARAMS.height_mm,
        ]
        assert upright["position_mm"][2] == PARAMS.height_mm / 2
    # Beam: full span long, one section square, sitting on top.
    beam = _part(spec, "Top beam")
    assert beam["size_mm"] == [
        PARAMS.span_mm,
        PARAMS.section_mm,
        PARAMS.section_mm,
    ]
    assert beam["position_mm"] == [
        0.0,
        0.0,
        PARAMS.height_mm + PARAMS.section_mm / 2,
    ]
    # Feet: section wide, base-depth long, foot-height tall,
    # centred under their uprights.
    for foot_name, upright in (
        ("Base foot, left", left),
        ("Base foot, right", right),
    ):
        foot = _part(spec, foot_name)
        assert foot["size_mm"] == [
            PARAMS.section_mm,
            PARAMS.base_depth_mm,
            PARAMS.foot_height_mm,
        ]
        assert foot["position_mm"][0] == upright["position_mm"][0]
        assert foot["position_mm"][2] == PARAMS.foot_height_mm / 2
    # Carriage: at the parameter's carriage position, hanging
    # below the top of the uprights.
    carriage = _part(spec, "Travelling carriage")
    assert carriage["size_mm"] == [
        PARAMS.carriage_width_mm,
        PARAMS.section_mm,
        PARAMS.carriage_height_mm,
    ]
    assert carriage["position_mm"] == [
        PARAMS.carriage_x_mm,
        0.0,
        PARAMS.height_mm - PARAMS.carriage_height_mm / 2,
    ]
    # Spool: under the carriage, axis along the depth.
    spool = _part(spec, "Spool drum")
    assert spool["size_mm"] == [
        2 * PARAMS.spool_radius_mm,
        PARAMS.spool_length_mm,
        2 * PARAMS.spool_radius_mm,
    ]
    assert spool["position_mm"] == [
        PARAMS.carriage_x_mm,
        0.0,
        PARAMS.height_mm
        - PARAMS.carriage_height_mm
        - PARAMS.spool_radius_mm,
    ]
    # Suspension: pivot under the carriage at full height, load
    # at the mid suspension length, straight down.
    low, high = PARAMS.suspension_range_mm
    mid = (low + high) / 2
    assert spec["pivot_mm"] == [PARAMS.carriage_x_mm, 0.0, PARAMS.height_mm]
    assert spec["suspension_length_mm"] == mid
    line = _part(spec, "Suspension line")
    assert line["size_mm"][2] == mid
    assert line["position_mm"] == [
        PARAMS.carriage_x_mm,
        0.0,
        PARAMS.height_mm - mid / 2,
    ]
    mass = _part(spec, "Suspended mass")
    assert mass["position_mm"] == [
        PARAMS.carriage_x_mm,
        0.0,
        PARAMS.height_mm - mid,
    ]
    assert spec["overall_mm"] == [
        PARAMS.span_mm,
        PARAMS.base_depth_mm,
        PARAMS.height_mm + PARAMS.section_mm,
    ]


def test_spec_is_json_safe_and_coloured():
    spec = scene_spec_from_params(PARAMS)
    json.dumps(spec)  # must not raise
    assert len(spec["parts"]) >= 9
    for part in spec["parts"]:
        assert set(part) == {"name", "size_mm", "position_mm", "colour"}
        assert len(part["size_mm"]) == 3
        assert len(part["position_mm"]) == 3
        assert part["colour"].startswith("#") and len(part["colour"]) == 7


def test_changing_a_param_changes_the_spec():
    base = scene_spec_from_params(PARAMS)
    wider = scene_spec_from_params(
        GantryParameters(**{**PARAMS.__dict__, "span_mm": 900.0})
    )
    assert wider != base
    assert _part(wider, "Top beam")["size_mm"][0] == 900.0
    taller = scene_spec_from_params(
        GantryParameters(**{**PARAMS.__dict__, "height_mm": 1400.0})
    )
    assert _part(taller, "Upright, left")["size_mm"][2] == 1400.0
    moved = scene_spec_from_params(
        GantryParameters(**{**PARAMS.__dict__, "carriage_x_mm": -80.0})
    )
    assert _part(moved, "Travelling carriage")["position_mm"][0] == -80.0
    assert _part(moved, "Travelling carriage") != _part(
        base, "Travelling carriage"
    )


def test_default_params_produce_the_default_machine():
    spec = scene_spec_from_params(GantryParameters())
    beam = _part(spec, "Top beam")
    assert beam["size_mm"][0] == GantryParameters().span_mm
    assert beam["position_mm"][2] == (
        GantryParameters().height_mm + GantryParameters().section_mm / 2
    )


# ------------------------------------------------------------ the robot


def _robot_part(spec: dict, name: str) -> dict:
    for part in spec["robot_parts"]:
        if part["name"] == name:
            return part
    raise AssertionError(f"no robot part named {name!r}")


def test_robot_parts_present_and_prefixed():
    spec = scene_spec_from_params(PARAMS)
    robot = spec["robot_parts"]
    assert robot, "the scene carries the robot"
    for part in robot:
        assert part["name"].startswith("Robot — ")
        assert part["shape"] in ("box", "cylinder", "sphere")
    names = [p["name"] for p in robot]
    for landmark in (
        "Robot — Head",
        "Robot — Visor",
        "Robot — Shoulder",
        "Robot — Elbow",
        "Robot — Wrist",
        "Robot — Gripper palm",
        "Robot — Rest arm upper",
        "Robot — Rest arm forearm",
    ):
        assert landmark in names, landmark
    assert sum("Wheel" in n for n in names) == 2
    assert sum("Eye" in n for n in names) == 2
    assert sum("Gripper prong" in n for n in names) == 2
    # Machine parts are untouched by the robot: exactly the
    # four pinned keys, and no robot names among them.
    for part in spec["parts"]:
        assert set(part) == {"name", "size_mm", "position_mm", "colour"}
        assert not part["name"].startswith("Robot — ")


def test_robot_pose_is_the_working_point_hold():
    spec = scene_spec_from_params(PARAMS)
    low, high = PARAMS.suspension_range_mm
    mid = (low + high) / 2
    target = [PARAMS.carriage_x_mm, 0.0, PARAMS.height_mm - mid]
    assert spec["robot_pose"] == {
        "action": "hold",
        "grip_open": 0.15,
        "target_mm": target,
    }
    # The wrist sits AT the working point: the robot is
    # holding the suspended load where the load hangs.
    wrist = _robot_part(spec, "Robot — Wrist")
    assert wrist["position_mm"] == pytest.approx(target, abs=1e-6)
    palm = _robot_part(spec, "Robot — Gripper palm")
    assert palm["position_mm"] == pytest.approx(target, abs=1e-6)
    # The prongs straddle the load position in Y and hang
    # below the hand.
    spread = (0.006 + 0.014 * 0.15) * 1000.0
    prongs = [p for p in spec["robot_parts"] if "Gripper prong" in p["name"]]
    ys = sorted(p["position_mm"][1] for p in prongs)
    assert ys[0] < target[1] < ys[1]
    assert ys[0] == pytest.approx(target[1] - spread)
    assert ys[1] == pytest.approx(target[1] + spread)
    for prong in prongs:
        assert prong["position_mm"][2] < target[2]


def test_robot_scales_with_the_design():
    base = scene_spec_from_params(PARAMS)
    taller = scene_spec_from_params(
        GantryParameters(**{**PARAMS.__dict__, "height_mm": 1950.0})
    )
    head_base = _robot_part(base, "Robot — Head")
    head_taller = _robot_part(taller, "Robot — Head")
    # Head top tracks the layout height (0.92 of the design
    # height) in both designs.
    from mimforge.visuals import robot_layout

    taller_params = GantryParameters(
        **{**PARAMS.__dict__, "height_mm": 1950.0}
    )
    for spec, params in ((base, PARAMS), (taller, taller_params)):
        head = _robot_part(spec, "Robot — Head")
        layout = robot_layout(params)
        assert head["position_mm"][2] + head["size_mm"][2] / 2 == (
            pytest.approx(layout.height_m * 1000.0)
        )
    assert head_taller["size_mm"][2] > head_base["size_mm"][2]
    wider = scene_spec_from_params(
        GantryParameters(**{**PARAMS.__dict__, "span_mm": 1200.0})
    )
    # A wider span stations the robot further out.
    assert _robot_part(wider, "Robot — Head")["position_mm"][0] > (
        head_base["position_mm"][0]
    )


# --------------------------------------------------------- apparatus props

PROPS = [
    {
        "name": "Electrolytic cell",
        "shape": "box",
        "size_mm": [180.0, 120.0, 90.0],
        "colour": "#9aa3ab",
        "at": "bench",
        "offset_mm": [0.0, 0.0, 45.0],
    },
    {
        "name": "Anode",
        "shape": "cylinder",
        "size_mm": [12.0, 12.0, 140.0],
        "colour": "#bf993f",
        "at": "bench",
        "offset_mm": [-40.0, 0.0, 110.0],
    },
    {
        "name": "Cathode",
        "shape": "cylinder",
        "size_mm": [12.0, 12.0, 140.0],
        "colour": "#6b7580",
        "at": "working_point",
        "offset_mm": [40.0, 0.0, 0.0],
    },
]


def test_props_resolve_against_their_base_points():
    spec = scene_spec_from_params(PARAMS, scene_props=PROPS)
    apparatus = spec["apparatus_parts"]
    assert [p["name"] for p in apparatus] == [
        "Electrolytic cell",
        "Anode",
        "Cathode",
    ]
    for part in apparatus:
        assert set(part) == {
            "name", "shape", "size_mm", "position_mm", "colour",
        }
    low, high = PARAMS.suspension_range_mm
    mid = (low + high) / 2
    cell = apparatus[0]
    assert cell["position_mm"] == [PARAMS.carriage_x_mm, 0.0, 45.0]
    assert cell["size_mm"] == [180.0, 120.0, 90.0]
    anode = apparatus[1]
    assert anode["position_mm"] == [PARAMS.carriage_x_mm - 40.0, 0.0, 110.0]
    cathode = apparatus[2]
    assert cathode["position_mm"] == [
        PARAMS.carriage_x_mm + 40.0,
        0.0,
        PARAMS.height_mm - mid,
    ]


def test_prop_at_working_point_with_zero_offset_is_the_load_centre():
    props = [
        {
            "name": "Load marker",
            "shape": "sphere",
            "size_mm": [20.0, 20.0, 20.0],
            "colour": "#00e5ff",
            "at": "working_point",
            "offset_mm": [0.0, 0.0, 0.0],
        }
    ]
    spec = scene_spec_from_params(PARAMS, scene_props=props)
    (marker,) = spec["apparatus_parts"]
    low, high = PARAMS.suspension_range_mm
    mid = (low + high) / 2
    assert marker["position_mm"] == [
        PARAMS.carriage_x_mm,
        0.0,
        PARAMS.height_mm - mid,
    ]
    # The same point the suspended mass hangs at and the robot
    # pose targets.
    mass = _part(spec, "Suspended mass")
    assert marker["position_mm"] == mass["position_mm"]
    assert marker["position_mm"] == spec["robot_pose"]["target_mm"]


def test_malformed_props_are_dropped_silently():
    bad = [
        {"name": "No shape", "size_mm": [1, 1, 1],
         "colour": "#112233", "at": "bench"},
        {"name": "Bad shape", "shape": "cone", "size_mm": [1, 1, 1],
         "colour": "#112233", "at": "bench"},
        {"name": "Bad base", "shape": "box", "size_mm": [1, 1, 1],
         "colour": "#112233", "at": "ceiling"},
        {"name": "Zero size", "shape": "box", "size_mm": [1, 0, 1],
         "colour": "#112233", "at": "bench"},
        {"name": "Negative size", "shape": "box", "size_mm": [1, -2, 1],
         "colour": "#112233", "at": "bench"},
        {"name": "Short size", "shape": "box", "size_mm": [1, 1],
         "colour": "#112233", "at": "bench"},
        {"name": "Text size", "shape": "box", "size_mm": [1, "x", 1],
         "colour": "#112233", "at": "bench"},
        {"name": "Bad offset", "shape": "box", "size_mm": [1, 1, 1],
         "colour": "#112233", "at": "bench", "offset_mm": [0, 0]},
        {"name": "Bad colour", "shape": "box", "size_mm": [1, 1, 1],
         "colour": "red", "at": "bench"},
        {"shape": "box", "size_mm": [1, 1, 1],
         "colour": "#112233", "at": "bench"},
        {"name": "", "shape": "box", "size_mm": [1, 1, 1],
         "colour": "#112233", "at": "bench"},
        "not a dict",
        None,
        42,
    ]
    spec = scene_spec_from_params(PARAMS, scene_props=bad + PROPS[:1])
    # Only the one valid declaration survives.
    assert [p["name"] for p in spec["apparatus_parts"]] == [
        "Electrolytic cell"
    ]
    # When nothing resolves, there is no key at all.
    spec_none = scene_spec_from_params(PARAMS, scene_props=bad)
    assert "apparatus_parts" not in spec_none


def test_no_props_means_no_apparatus_key_and_an_identical_spec():
    base = scene_spec_from_params(PARAMS)
    assert "apparatus_parts" not in base
    assert scene_spec_from_params(PARAMS, scene_props=None) == base
    assert scene_spec_from_params(PARAMS, scene_props=[]) == base
    assert scene_spec_from_params(PARAMS, scene_props="junk") == base
    json.dumps(base)  # still JSON-safe


# -------------------------------------------------------------- assets


def test_three_js_assets_carry_the_library_markers():
    three, orbit = three_js_assets()
    assert isinstance(three, bytes) and isinstance(orbit, bytes)
    assert b"Copyright 2010-2021 Three.js Authors" in three
    assert b"THREE" in three
    assert b"OrbitControls" in orbit
    assert b"THREE.OrbitControls = OrbitControls" in orbit


def test_asset_files_on_disk_match_the_loader(tmp_path):
    root = Path(__file__).resolve().parents[1] / "src" / "mimforge" / "assets"
    three, orbit = three_js_assets()
    assert three == (root / "three.min.js").read_bytes()
    assert orbit == (root / "orbitcontrols.min.js").read_bytes()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_recorded_revision_matches_what_node_reports():
    root = Path(__file__).resolve().parents[1] / "src" / "mimforge" / "assets"
    script = (
        "const fs=require('fs'),vm=require('vm');"
        "const s={console};s.globalThis=s;s.self=s;s.window=s;"
        "vm.createContext(s);"
        f"vm.runInContext(fs.readFileSync({str(root / 'three.min.js')!r},'utf8'),s);"
        "process.stdout.write(String(s.THREE.REVISION));"
    )
    proc = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, timeout=60
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == THREE_REVISION
