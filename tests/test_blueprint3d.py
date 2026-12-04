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
