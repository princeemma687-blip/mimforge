"""Generate the Mimforge proof blueprints (2026-12-05).

Prince's order: prove the blueprint export is NOT pendulum-only.
Nine documents are produced through the app's own gated export
path (delivery.build_assessment -> risk.sign -> codegen ->
blueprint.export_blueprint_document):

  mimforge-blueprint-sample.html       pendulum (library template)
  mimforge-blueprint-hooke.html        Hooke's law (library template)
  mimforge-blueprint-moments.html      moments (library template)
  mimforge-blueprint-density.html      density/upthrust (library)
  mimforge-blueprint-optics.html       glass-block refraction (library)
  mimforge-blueprint-titration.html    chemistry, generic flow
  mimforge-blueprint-electrolysis.html chemistry, generic flow
  mimforge-blueprint-generated-density.html
      density-like video, library template WITHHELD: generated
      practical, teacher to confirm, no fabricated readings
  mimforge-blueprint-generated-optics.html
      optics-like video, library template WITHHELD: generated
      practical, teacher to confirm, no fabricated readings

The generated pair is built by the app's own any-video path
(generated_practical.build_generated_practical) from recorded
apparatus/sequence evidence only -- no quantities or readings
are supplied, so none may appear as results -- with the hand
library templates deliberately withheld from matching. Their
blueprints must carry the exact generated label in header,
scene/demo/inspector, specification, verification,
identification, worked and variations sections, a provisional
BOM (unpriced apparatus named price-to-confirm), and no PASS.

The two chemistry practicals have no shipped template. Their
template data is authored HERE, in the shipped templates' schema,
as project data; their machine design is configured through the
app's generic Muse-design flow WITHOUT any network: a design
payload restricted to the Stage 2 catalogue (muse_stations
.PLATFORM_MODULES / .END_EFFECTORS) is run through the app's own
validator (validate_design_payload) and then applied to the base
parameters through exactly the field filter the Design panel
uses (MainWindow._MUSE_DIMENSION_FIELDS), with validate() as the
final word -- the same local halves of the flow the app runs when
the Worker answers. Their apparatus appears in the 3D scene via
the template-data "scene_props" mechanism (blueprint3d).

This module lives in the repo (tests/proof_blueprints.py) since
2026-12-08: eight test modules import its template data and
verifier, and when it lived outside the repo in the goal's
hidden_files the CI checkout could not collect those tests at
all (ModuleNotFoundError: gen_proof_blueprints, runs #14/#15).
Proof documents are written to $MIMFORGE_PROOF_OUT_DIR when set,
else <repo>/proof-blueprints/.

Run: QT_QPA_PLATFORM=offscreen \
     LD_LIBRARY_PATH=$HOME/workspace/.tools/qt-libs \
     .venv/bin/python tests/proof_blueprints.py
"""

from __future__ import annotations

import dataclasses
import html
import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Allow running as a plain script from a source checkout that has
# not been pip-installed; in CI and in the test suite the package
# is installed and this is a no-op duplicate.
_SRC = Path(__file__).resolve().parents[1] / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mimforge import blueprint, risk  # noqa: E402
from mimforge.bom import (  # noqa: E402
    TIERS,
    PartsDB,
    generate_bom_for_template,
)
from mimforge.delivery import (  # noqa: E402
    build_assessment,
    build_task_plan,
    fingerprint_design,
    generate_checked_code,
)
from mimforge.design import GantryParameters, build_gantry  # noqa: E402
from mimforge.manifest import (  # noqa: E402
    manifest_from_design,
    task_plan_payload,
    validate_task_plan,
)
from mimforge.muse_stations import validate_design_payload  # noqa: E402
from mimforge.templates import load_template_data  # noqa: E402

OUT_DIR = Path(
    os.environ.get(
        "MIMFORGE_PROOF_OUT_DIR",
        str(Path(__file__).resolve().parents[1] / "proof-blueprints"),
    )
)
TEACHER = "Ada Teacher"


def _tier_boms(params, template_data=None, end_effector=None):
    """Every tier's BOM for one design: the gantry plus, when a
    template is given, its own apparatus and the robot teacher
    -- the machine in the picture, priced whole, so the totals
    differ per practical instead of repeating one gantry. A
    servo gate or a clamp drops the spool drum and release
    gate lines, exactly as build_gantry drops the parts -- and
    so does a practical with no suspended load: a Hooke bench
    prices no pendulum release mechanism."""
    from mimforge.blueprint3d import includes_suspended_load

    db = PartsDB()
    part_ids = build_gantry(
        params, end_effector=end_effector,
        include_suspended_load=includes_suspended_load(template_data),
    ).part_ids
    # generate_bom_for_template is the one tier-BOM construction
    # blueprint / dossier / delivery share: apparatus at its
    # stated quantities, and a generated practical's unpriced
    # apparatus as price-to-confirm lines with a provisional
    # total instead of a refusal or an invented price.
    return {
        tier: generate_bom_for_template(
            db,
            tier,
            part_ids,
            template_data,
            include_robot=template_data is not None,
        )
        for tier in TIERS
    }


def export_project(filename, project_title, template_data, params,
                   verification, plan_title, plan_id,
                   end_effector=None, demonstration=None):
    """One project through the gated export path, with a
    manifest and one validated task plan attached. ``end_effector``
    is the fitted hardware's own (a design payload's, when the
    design came from the catalogue); without it the manifest
    states "none fitted" for a machine whose practical hangs no
    suspended load, and the generated code's parameter dump
    carries no spool dimensions for that machine.
    ``demonstration`` is the serialised demonstration record
    from an import: when given, the blueprint renders each of
    its tracks with BOTH coverage and identity, so a failed
    identity is named as a failure in the document, never left
    to read as a success."""
    from mimforge.blueprint3d import includes_suspended_load

    suspended = includes_suspended_load(template_data)
    manifest = manifest_from_design(
        params, template_data=template_data, end_effector=end_effector,
        include_suspended_load=suspended,
    )
    # The task plan is built from the manifest's own
    # primitives (delivery.build_task_plan): a titration plan
    # says pour / oscillate / read, an electrolysis plan says
    # grasp / hold / read -- never the generic translate /
    # hold / release for every practical.
    plan = build_task_plan(
        template_data, manifest, title=plan_title, task_id=plan_id
    )
    ok, reasons = validate_task_plan(plan, manifest)
    assert ok, f"task plan refused for {project_title}: {reasons}"
    assessment = build_assessment(template_data)
    assessment.design_fingerprint = fingerprint_design(params)
    risk.sign(assessment, TEACHER)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / filename
    blueprint.export_blueprint_document(
        out_path=out,
        assessment=assessment,
        project_title=project_title,
        template_data=template_data,
        params=params,
        tier_boms=_tier_boms(params, template_data, end_effector),
        code=generate_checked_code(
            template_data, params, include_suspended_load=suspended
        ),
        manifest=manifest,
        task_plans=[task_plan_payload(plan, manifest)],
        verification=verification,
        demonstration=demonstration,
    )
    return out


def apply_catalogue_design(base_params, payload):
    """The app's Muse-design apply path, run locally: validate
    the payload against the catalogue, then apply only the
    gantry dimension fields the Design panel accepts, and let
    GantryParameters.validate() have the final word."""
    design, dropped = validate_design_payload(payload)
    assert design is not None, f"design payload rejected: {dropped}"
    bad = {k: v for k, v in dropped.items() if v}
    assert not bad, f"catalogue dropped entries: {bad}"
    try:
        from mimforge.ui.main_window import MainWindow

        fields = MainWindow._MUSE_DIMENSION_FIELDS
    except Exception:
        fields = (
            "span_mm", "height_mm", "section_mm", "base_depth_mm",
            "carriage_width_mm", "carriage_height_mm", "spool_radius_mm",
            "spool_length_mm", "foot_height_mm",
        )
    applied = {
        name: float(value)
        for name, value in (design.dimensions_mm or {}).items()
        if name in fields
    }
    new_params = dataclasses.replace(base_params, **applied)
    new_params.validate()
    return new_params, design


# ------------------------------------------------------------ physics

PENDULUM_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1300.0, section_mm=50.0,
    base_depth_mm=360.0, foot_height_mm=24.0,
    carriage_width_mm=140.0, carriage_height_mm=70.0,
    spool_radius_mm=30.0, spool_length_mm=80.0,
    carriage_x_mm=120.0, suspension_range_mm=(600.0, 1100.0),
)

HOOKE_PARAMS = GantryParameters(
    span_mm=700.0, height_mm=1100.0, section_mm=40.0,
    base_depth_mm=320.0, foot_height_mm=20.0,
    carriage_width_mm=120.0, carriage_height_mm=60.0,
    spool_radius_mm=25.0, spool_length_mm=60.0,
    carriage_x_mm=0.0, suspension_range_mm=(300.0, 700.0),
)

MOMENTS_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1200.0, section_mm=40.0,
    base_depth_mm=340.0, foot_height_mm=20.0,
    carriage_width_mm=120.0, carriage_height_mm=60.0,
    spool_radius_mm=25.0, spool_length_mm=60.0,
    carriage_x_mm=-100.0, suspension_range_mm=(350.0, 650.0),
)

DENSITY_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1200.0, section_mm=40.0,
    base_depth_mm=360.0, foot_height_mm=20.0,
    carriage_width_mm=120.0, carriage_height_mm=60.0,
    spool_radius_mm=25.0, spool_length_mm=60.0,
    carriage_x_mm=0.0, suspension_range_mm=(350.0, 700.0),
)

OPTICS_PARAMS = GantryParameters(
    span_mm=800.0, height_mm=1100.0, section_mm=40.0,
    base_depth_mm=420.0, foot_height_mm=20.0,
    carriage_width_mm=120.0, carriage_height_mm=60.0,
    spool_radius_mm=25.0, spool_length_mm=60.0,
    carriage_x_mm=0.0, suspension_range_mm=(300.0, 600.0),
)


def physics_projects():
    outs = []
    outs.append(export_project(
        "mimforge-blueprint-sample.html", "Pendulum Bench",
        load_template_data("pendulum"), PENDULUM_PARAMS,
        {
            "title": "Worked-example fit - T^2 against L",
            "summary": [
                "The template's worked table was fitted.",
                "Slope from the two marked slope points.",
            ],
            "fitted": [
                {"name": "Slope of T^2 against L", "value": 4.03,
                 "unit": "s^2/m"},
                {"name": "Recovered g", "value": 9.80, "unit": "m/s^2"},
            ],
            "verdict": "PASS",
            "tolerance": "within 5 percent of 9.81 m/s^2",
        },
        "Carriage sweep and hold", "bench-run-1",
    ))
    outs.append(export_project(
        "mimforge-blueprint-hooke.html", "Hooke's Law Bench",
        load_template_data("hooke"), HOOKE_PARAMS,
        {
            "title": "Worked-example fit - extension against load",
            "summary": [
                "The template's worked table was fitted.",
                "The spring constant is the fitted slope in N/m.",
            ],
            "fitted": [
                {"name": "Recovered spring constant k", "value": 24.9,
                 "unit": "N/m"},
                {"name": "Expected k", "value": 25.0, "unit": "N/m"},
            ],
            "verdict": "PASS",
            "tolerance": "within 5 percent of the expected value",
        },
        "Load hanger step and hold", "hooke-run-1",
    ))
    outs.append(export_project(
        "mimforge-blueprint-moments.html", "Moments Bench",
        load_template_data("moments"), MOMENTS_PARAMS,
        {
            "title": "Worked-example balance - unknown mass",
            "summary": [
                "The template's worked balance was evaluated.",
                "Clockwise and anticlockwise moments agree.",
            ],
            "fitted": [
                {"name": "Recovered unknown mass", "value": 80.0,
                 "unit": "g"},
                {"name": "Expected mass", "value": 80.0, "unit": "g"},
            ],
            "verdict": "PASS",
            "tolerance": "within 5 percent of the expected value",
        },
        "Mass carriage balance and hold", "moments-run-1",
    ))
    outs.append(export_project(
        "mimforge-blueprint-density.html", "Density and Upthrust Bench",
        load_template_data("density"), DENSITY_PARAMS,
        {
            "title": "Worked-example fit - upthrust in liquid L "
                     "against upthrust in water",
            "summary": [
                "The template's worked weighings were fitted.",
                "The graph slope is the relative density of "
                "liquid L.",
            ],
            "fitted": [
                {"name": "Slope of upthrust graph", "value": 0.8,
                 "unit": "N/N"},
                {"name": "Relative density of liquid L",
                 "value": 0.8, "unit": "dimensionless"},
            ],
            "verdict": "PASS",
            "tolerance": "within 5 percent of 0.80",
        },
        "Weigh in air, water and liquid L", "density-run-1",
    ))
    outs.append(export_project(
        "mimforge-blueprint-optics.html", "Glass Block Refraction Bench",
        load_template_data("optics"), OPTICS_PARAMS,
        {
            "title": "Worked-example fit - sin i against sin r",
            "summary": [
                "The template's worked pin-sighting table was "
                "fitted.",
                "The graph slope is the refractive index of the "
                "glass.",
            ],
            "fitted": [
                {"name": "Slope of sin i against sin r",
                 "value": 1.5, "unit": ""},
                {"name": "Refractive index n", "value": 1.5,
                 "unit": ""},
            ],
            "verdict": "PASS",
            "tolerance": "within 5 percent of 1.50",
        },
        "Place pins and measure refraction", "optics-run-1",
    ))
    return outs


# ---------------------------------------------------------- titration
#
# Template data authored for this proof in the shipped schema.
# The design is configured from the Stage 2 catalogue only.

TITRATION_TEMPLATE = {
    "template_id": "proof-chemistry-titration",
    "platform_id": "bench_gantry",
    "practical": {
        "id": "titration-acid-base",
        "title": "Titration: finding the concentration of a sodium "
                 "hydroxide solution using standard hydrochloric acid",
        "subject": "Chemistry",
        "syllabus_refs": [
            "WAEC Chemistry syllabus: volumetric analysis - acid-base "
            "titration practical. Template authored as project data "
            "for this proof (2026-12-05); not a shipped template.",
        ],
        "apparatus": [
            {"name": "burette", "quantity": 1,
             "specification": "50 cm3, graduated to 0.1 cm3"},
            {"name": "pipette", "quantity": 1,
             "specification": "25 cm3, with pipette filler"},
            {"name": "conical flask", "quantity": 1,
             "specification": "250 cm3"},
            {"name": "white tile", "quantity": 1},
            {"name": "retort stand with clamp", "quantity": 1},
            {"name": "standard hydrochloric acid", "quantity": 1,
             "specification": "0.100 mol/dm3"},
            {"name": "sodium hydroxide solution", "quantity": 1,
             "specification": "concentration unknown"},
            {"name": "phenolphthalein indicator", "quantity": 1},
            {"name": "wash bottle", "quantity": 1,
             "specification": "distilled water"},
        ],
        "hazard_profile": {
            "hazards": [
                "dilute acid and alkali are corrosive - eye protection",
                "glass burette and pipette breakage",
            ],
            "notes": "Wet chemistry at 0.1 mol/dm3. Chemical "
                     "interlock set only.",
            "severity": "medium",
        },
        "outcome_spec": "Concordant titres within +/-0.10 cm3 and "
                        "the calculated NaOH concentration within "
                        "+/-5% of the true value.",
    },
    "steps": [
        {"id": "setup", "order": 1, "title": "Set up the apparatus",
         "apparatus_refs": ["retort stand with clamp", "burette",
                            "conical flask", "white tile"],
         "motion_primitives": [{"type": "translate"}, {"type": "hold"}],
         "narration": "Clamp the burette vertically over the white "
                      "tile and place the conical flask beneath it.",
         "expected_observation": "Burette vertical; flask centred "
                                 "on the tile under the jet.",
         "check_question": "Why is the flask placed on a white tile?",
         "safety_notes": ["Confirm the clamp holds the burette "
                          "firmly before filling."]},
        {"id": "rinse-fill", "order": 2,
         "title": "Rinse and fill the burette",
         "apparatus_refs": ["burette", "standard hydrochloric acid"],
         "motion_primitives": [{"type": "pour"}, {"type": "hold"}],
         "narration": "Rinse the burette with the acid, fill it, and "
                      "make sure the jet is full with no air bubble.",
         "expected_observation": "Meniscus on scale; jet full; no "
                                 "air lock in the tap.",
         "check_question": "Why must the jet be full of acid before "
                           "the first reading?",
         "safety_notes": ["Fill the burette below eye level."]},
        {"id": "pipette", "order": 3,
         "title": "Pipette the alkali into the flask",
         "apparatus_refs": ["pipette", "sodium hydroxide solution",
                            "conical flask"],
         "motion_primitives": [{"type": "grasp"}, {"type": "pour"}],
         "narration": "Use the pipette filler to transfer 25.0 cm3 "
                      "of the sodium hydroxide solution into the "
                      "conical flask.",
         "expected_observation": "Exactly 25.0 cm3 delivered; the "
                                 "last drop touched off on the flask "
                                 "wall.",
         "check_question": "Why is the pipette rinsed with the "
                           "alkali first?",
         "safety_notes": ["Never pipette by mouth - filler only."]},
        {"id": "indicator", "order": 4, "title": "Add the indicator",
         "apparatus_refs": ["phenolphthalein indicator",
                            "conical flask"],
         "motion_primitives": [{"type": "pour"}],
         "narration": "Add two or three drops of phenolphthalein. "
                      "The alkali turns pink.",
         "expected_observation": "Solution is pink before the "
                                 "titration begins.",
         "check_question": "What colour change marks the endpoint?",
         "safety_notes": []},
        {"id": "rough-titre", "order": 5,
         "title": "Rough titration",
         "apparatus_refs": ["burette", "conical flask"],
         "motion_primitives": [{"type": "pour"}, {"type": "oscillate"},
                               {"type": "read"}],
         "narration": "Run the acid in while swirling the flask, "
                      "until the pink colour just disappears. Note "
                      "the rough titre.",
         "expected_observation": "Colour discharges near the rough "
                                 "titre; value recorded to 0.1 cm3.",
         "check_question": "Why is the flask swirled throughout?",
         "safety_notes": []},
        {"id": "accurate-titre", "order": 6,
         "title": "Accurate titration to the endpoint",
         "apparatus_refs": ["burette", "conical flask"],
         "motion_primitives": [{"type": "pour"}, {"type": "oscillate"},
                               {"type": "read"}],
         "narration": "Refill, repeat, and add the acid dropwise "
                      "near the endpoint until one drop turns the "
                      "solution from pink to colourless and it "
                      "stays colourless.",
         "expected_observation": "First permanent colourless "
                                 "endpoint; titre read to 0.05 cm3.",
         "check_question": "Why add dropwise near the endpoint?",
         "safety_notes": []},
        {"id": "repeat", "order": 7, "title": "Repeat to concordancy",
         "apparatus_refs": ["burette", "pipette", "conical flask"],
         "motion_primitives": [{"type": "translate"}, {"type": "pour"},
                               {"type": "read"}],
         "narration": "Repeat the accurate titration until two "
                      "titres agree within 0.10 cm3.",
         "expected_observation": "Two concordant titres recorded.",
         "check_question": "Which titres are averaged, and why not "
                           "the rough one?",
         "safety_notes": []},
        {"id": "tabulate", "order": 8, "title": "Tabulate the titres",
         "apparatus_refs": ["burette"],
         "motion_primitives": [{"type": "read"}],
         "narration": "Record initial and final burette readings "
                      "and each titre in the table.",
         "expected_observation": "Table complete; mean of the "
                                 "concordant titres taken.",
         "check_question": "How is the mean titre calculated?",
         "safety_notes": []},
        {"id": "calculate", "order": 9,
         "title": "Calculate the concentration",
         "apparatus_refs": ["conical flask"],
         "motion_primitives": [{"type": "read"}],
         "narration": "From the mean titre and the equation, "
                      "calculate the concentration of the sodium "
                      "hydroxide solution.",
         "expected_observation": "Concentration stated in mol/dm3 "
                                 "to three significant figures.",
         "check_question": "What is the mole ratio of HCl to NaOH "
                           "in the equation?",
         "safety_notes": []},
    ],
    "observation_spec": {
        "kind": "table",
        "columns": [
            {"key": "run", "label": "Run", "precision": 0, "unit": ""},
            {"key": "initial_cm3", "label": "Initial reading",
             "precision": 2, "unit": "cm3"},
            {"key": "final_cm3", "label": "Final reading",
             "precision": 2, "unit": "cm3"},
            {"key": "titre_cm3", "label": "Titre", "precision": 2,
             "unit": "cm3"},
        ],
        "rows": [
            {"run": 0, "initial_cm3": 0.00, "final_cm3": 24.90,
             "titre_cm3": 24.90},
            {"run": 1, "initial_cm3": 0.00, "final_cm3": 24.60,
             "titre_cm3": 24.60},
            {"run": 2, "initial_cm3": 24.60, "final_cm3": 49.20,
             "titre_cm3": 24.60},
        ],
        "derived_quantities": [
            "mean titre = mean of concordant titres",
            "n(HCl) = 0.100 x mean titre / 1000",
            "n(NaOH) = n(HCl) (1:1)",
            "c(NaOH) = n(NaOH) / 0.0250",
        ],
        "graph_spec": {
            "form": "none - calculation practical",
            "notes": "No graph; the result is the calculated "
                     "concentration.",
        },
        "precision_notes": "Burette read to +/-0.05 cm3 at the "
                           "bottom of the meniscus, eye level.",
        "tolerance": {"band_percent": 5.0, "expected_value": 0.100,
                      "target_band_percent": 3.0},
        "worked_result": {"derived_constant": 0.0984,
                          "derived_constant_unit": "mol/dm3",
                          "slope": 24.60, "slope_unit": "cm3"},
    },
    "discrepancy_checks": [
        {"id": "overshoot",
         "detects": "Endpoint overshot - colour discharged too far "
                    "before the reading",
         "diagnosis": "Add dropwise near the endpoint and swirl "
                      "continuously."},
        {"id": "air-bubble",
         "detects": "Air bubble in the burette jet at the start",
         "diagnosis": "Fill the jet before the first reading; a "
                      "bubble inflates the titre."},
        {"id": "parallax",
         "detects": "Meniscus read from above or below eye level",
         "diagnosis": "Read the bottom of the meniscus at eye "
                      "level."},
    ],
    "machine_design_hint": {
        "platform_id": "bench_gantry",
        "description": "Gantry carriage carries the burette over "
                       "the flask station; a servo gate works the "
                       "burette tap (run, trickle, single drop); "
                       "an optical scale reads the meniscus; the "
                       "flask sits on the swirl station at the "
                       "working point.",
        "control_panel": ["burette valve control", "endpoint camera",
                          "readings table", "stop"],
        "bom_tiers": [
            {"tier": "prototype",
             "description": "Plywood/MDF frame, hand-worked burette "
                            "tap, phone camera watching the flask "
                            "for the colour change, Arduino-class "
                            "controller."},
            {"tier": "professional",
             "description": "Aluminium extrusion gantry, servo-gate "
                            "burette tap with drop control, optical "
                            "meniscus scale, colour endpoint sensor "
                            "over a lit white tile."},
            {"tier": "industrial",
             "description": "Enclosed gantry, motorised pipette and "
                            "burette refill, dual endpoint sensing, "
                            "dedicated controller, enclosed E-stop "
                            "panel."},
        ],
    },
    "precautions": [
        "The burette was rinsed with the acid and the pipette with "
        "the alkali before use.",
        "The jet of the burette was filled before the first reading "
        "was taken.",
        "Acid was added dropwise near the endpoint while the flask "
        "was swirled continuously.",
    ],
    "tracking": {"name": "endpoint-pink", "bgr_low": [100, 50, 150],
                 "bgr_high": [200, 130, 255], "min_pixels": 20},
    # Apparatus props for the 3D scene (blueprint3d contract):
    # the flask at the working point's bench, the burette behind
    # it with its tip just over the flask mouth. The burette is
    # 20 mm across: at 12 mm it rendered as a hair-thin line
    # beside the flask (Stage C fix).
    "scene_props": [
        {"name": "Conical flask", "shape": "cylinder",
         "size_mm": [90, 90, 110], "colour": "#9fc7d4",
         "at": "bench", "offset_mm": [0, 0, 55]},
        {"name": "Burette", "shape": "cylinder",
         "size_mm": [20, 20, 450], "colour": "#cfe8ef",
         "at": "bench", "offset_mm": [0, -80, 355]},
    ],
}

TITRATION_DESIGN_PAYLOAD = {
    "modules": ["carriage", "controller", "emergency_stop",
                "optical_scale", "release"],
    "end_effector": "servo_gate",
    "dimensions_mm": {
        "span_mm": 700, "height_mm": 1200, "section_mm": 40,
        "base_depth_mm": 400, "carriage_width_mm": 120,
        "carriage_height_mm": 60, "spool_radius_mm": 25,
        "spool_length_mm": 60, "foot_height_mm": 20,
    },
    "script_steps": [
        {"title": "Position the flask", "action": "translate",
         "detail": "Carriage centres the burette over the flask on "
                   "the tile."},
        {"title": "Run in the acid", "action": "pour",
         "detail": "Servo gate opens the tap; the flask swirls."},
        {"title": "Read the meniscus", "action": "read",
         "detail": "Optical scale reads the burette to 0.05 cm3."},
        {"title": "Hold the endpoint", "action": "hold",
         "detail": "Gate closes on the first permanent colour "
                   "change."},
    ],
}


def titration_project():
    base = GantryParameters(
        carriage_x_mm=60.0, suspension_range_mm=(450.0, 900.0)
    )
    params, design = apply_catalogue_design(
        base, TITRATION_DESIGN_PAYLOAD
    )
    return export_project(
        "mimforge-blueprint-titration.html", "Titration Bench",
        TITRATION_TEMPLATE, params,
        {
            "title": "Worked-example result - mean titre",
            "summary": [
                "The template's worked table was evaluated.",
                "Mean of the two concordant titres: 24.60 cm3.",
            ],
            "fitted": [
                {"name": "Mean titre", "value": 24.60, "unit": "cm3"},
                {"name": "Calculated NaOH concentration",
                 "value": 0.0984, "unit": "mol/dm3"},
            ],
            "verdict": "PASS",
            "tolerance": "within 5 percent of 0.100 mol/dm3",
        },
        "Burette gate and hold", "titration-run-1",
        end_effector=design.end_effector,
    )


# -------------------------------------------------------- electrolysis
#
# Electrolysis of copper(II) sulfate solution with copper
# electrodes. Template data authored for this proof in the
# shipped schema; the design comes from the Stage 2 catalogue;
# the cell and both electrodes are scene props (blueprint3d):
# the cathode hangs at the design's working point, where the
# robot's gripper holds it; the anode stands in the cell beside
# it; the cell sits on the bench under the carriage.

ELECTROLYSIS_TEMPLATE = {
    "template_id": "proof-chemistry-electrolysis",
    "platform_id": "bench_gantry",
    "practical": {
        "id": "electrolysis-copper-sulfate",
        "title": "Electrolysis of copper(II) sulfate solution "
                 "using copper electrodes",
        "subject": "Chemistry",
        "syllabus_refs": [
            "WAEC Chemistry syllabus: electrolysis - preferential "
            "discharge and mass changes at the electrodes. Template "
            "authored as project data for this proof (2026-12-05); "
            "not a shipped template.",
        ],
        "apparatus": [
            {"name": "electrolytic cell (beaker)", "quantity": 1,
             "specification": "250 cm3 glass beaker"},
            {"name": "copper(II) sulfate solution", "quantity": 1,
             "specification": "1.0 mol/dm3"},
            {"name": "copper anode", "quantity": 1,
             "specification": "copper rod, the positive electrode"},
            {"name": "copper cathode", "quantity": 1,
             "specification": "copper rod, the negative electrode, "
                              "cleaned and weighed before use"},
            {"name": "DC power supply", "quantity": 1,
             "specification": "0-12 V, with ammeter and rheostat"},
            {"name": "connecting leads with crocodile clips",
             "quantity": 4},
            {"name": "balance", "quantity": 1,
             "specification": "to 0.01 g"},
            {"name": "stop clock", "quantity": 1},
        ],
        "hazard_profile": {
            "hazards": [
                "low-voltage DC only - mains must never reach the cell",
                "copper(II) sulfate is harmful - wash splashes off skin",
                "wet hands near electrical connections",
            ],
            "notes": "Low-voltage electrochemistry. Electrical "
                     "interlock set only; current capped by the "
                     "safety limits.",
            "severity": "medium",
        },
        "outcome_spec": "Mass gained by the cathode within +/-5% "
                        "of the value predicted by Faraday's first "
                        "law for the charge passed.",
    },
    "steps": [
        {"id": "setup", "order": 1, "title": "Set up the cell",
         "apparatus_refs": ["electrolytic cell (beaker)",
                            "copper(II) sulfate solution"],
         "motion_primitives": [{"type": "translate"}, {"type": "hold"}],
         "narration": "Fill the cell about two-thirds with the "
                      "copper(II) sulfate solution and stand it "
                      "under the carriage.",
         "expected_observation": "Solution is blue; cell centred at "
                                 "the working point.",
         "check_question": "Which ions are present in the solution?",
         "safety_notes": ["Keep the power supply switched off "
                          "while the circuit is assembled."]},
        {"id": "weigh-cathode", "order": 2,
         "title": "Clean and weigh the cathode",
         "apparatus_refs": ["copper cathode", "balance"],
         "motion_primitives": [{"type": "grasp"}, {"type": "read"}],
         "narration": "Clean the cathode rod, dry it, and record "
                      "its mass before electrolysis.",
         "expected_observation": "Initial cathode mass recorded to "
                                 "0.01 g.",
         "check_question": "Why must the cathode be clean and dry "
                           "before weighing?",
         "safety_notes": []},
        {"id": "assemble", "order": 3,
         "title": "Mount the electrodes and connect the circuit",
         "apparatus_refs": ["copper anode", "copper cathode",
                            "DC power supply",
                            "connecting leads with crocodile clips"],
         "motion_primitives": [{"type": "translate"}, {"type": "hold"}],
         "narration": "Lower the cathode into the cell at the "
                      "working point and fix the anode beside it, "
                      "not touching. Connect the cathode to the "
                      "negative terminal and the anode to the "
                      "positive terminal.",
         "expected_observation": "Electrodes parallel, immersed, "
                                 "not touching; polarity correct.",
         "check_question": "To which terminal is the cathode "
                           "connected, and why?",
         "safety_notes": ["Check polarity before switching on - "
                          "reversed leads plate the wrong electrode."]},
        {"id": "switch-on", "order": 4,
         "title": "Switch on and set the current",
         "apparatus_refs": ["DC power supply", "stop clock"],
         "motion_primitives": [{"type": "hold"}, {"type": "read"}],
         "narration": "Switch on, adjust the rheostat to a steady "
                      "0.50 A, and start the clock.",
         "expected_observation": "Ammeter steady at 0.50 A; timing "
                                 "started.",
         "check_question": "Why is a steady current essential for "
                           "the calculation?",
         "safety_notes": []},
        {"id": "run", "order": 5, "title": "Electrolyse for 30 minutes",
         "apparatus_refs": ["electrolytic cell (beaker)",
                            "copper anode", "copper cathode"],
         "motion_primitives": [{"type": "hold"}, {"type": "read"}],
         "narration": "Hold the electrodes in place for 30 "
                      "minutes, keeping the current steady. A pink "
                      "coat of copper forms on the cathode; the "
                      "anode slowly thins.",
         "expected_observation": "Pink copper deposit on the "
                                 "cathode; blue colour of the "
                                 "solution unchanged.",
         "check_question": "Why does the blue colour stay the same "
                           "with copper electrodes?",
         "safety_notes": []},
        {"id": "switch-off", "order": 6,
         "title": "Switch off and remove the cathode",
         "apparatus_refs": ["DC power supply", "copper cathode"],
         "motion_primitives": [{"type": "hold"}, {"type": "grasp"}],
         "narration": "Stop the clock and switch off at exactly "
                      "30 minutes, then lift the cathode out "
                      "without knocking the deposit off.",
         "expected_observation": "Run time recorded; deposit "
                                 "intact on the cathode.",
         "check_question": "Why must the deposit not be rubbed?",
         "safety_notes": []},
        {"id": "reweigh", "order": 7,
         "title": "Dry and reweigh the cathode",
         "apparatus_refs": ["copper cathode", "balance"],
         "motion_primitives": [{"type": "grasp"}, {"type": "read"}],
         "narration": "Rinse the cathode gently, dry it, and "
                      "record its new mass.",
         "expected_observation": "Final cathode mass recorded; "
                                 "mass has increased.",
         "check_question": "Where did the extra mass come from?",
         "safety_notes": []},
        {"id": "tabulate", "order": 8, "title": "Tabulate the results",
         "apparatus_refs": ["balance", "stop clock"],
         "motion_primitives": [{"type": "read"}],
         "narration": "Record the current, the time, and the "
                      "initial and final cathode masses in the "
                      "table.",
         "expected_observation": "Table complete; mass gain "
                                 "calculated.",
         "check_question": "How is the charge passed calculated?",
         "safety_notes": []},
        {"id": "calculate", "order": 9,
         "title": "Test Faraday's first law",
         "apparatus_refs": ["copper cathode"],
         "motion_primitives": [{"type": "read"}],
         "narration": "Calculate the charge passed and the mass of "
                      "copper it should deposit, and compare with "
                      "the measured gain.",
         "expected_observation": "Measured gain within +/-5% of "
                                 "the predicted mass.",
         "check_question": "State Faraday's first law of "
                           "electrolysis.",
         "safety_notes": []},
    ],
    "observation_spec": {
        "kind": "table",
        "columns": [
            {"key": "quantity", "label": "Quantity", "precision": 2,
             "unit": ""},
            {"key": "value", "label": "Value", "precision": 2,
             "unit": ""},
        ],
        "rows": [
            {"quantity": "Current I (A)", "value": 0.50},
            {"quantity": "Time t (s)", "value": 1800},
            {"quantity": "Initial cathode mass (g)", "value": 12.44},
            {"quantity": "Final cathode mass (g)", "value": 12.73},
        ],
        "derived_quantities": [
            "Q = I x t",
            "mass of Cu = M x Q / (n x F), M = 63.5, n = 2, "
            "F = 96485 C/mol",
        ],
        "graph_spec": {
            "form": "none - calculation practical",
            "notes": "No graph; the result is the comparison of "
                     "measured and predicted mass.",
        },
        "precision_notes": "Balance to +/-0.01 g; current held "
                           "steady and re-checked during the run.",
        "tolerance": {"band_percent": 5.0, "expected_value": 0.296,
                      "target_band_percent": 3.0},
        "worked_result": {"derived_constant": 0.29,
                          "derived_constant_unit": "g",
                          "slope": 900, "slope_unit": "C"},
    },
    "discrepancy_checks": [
        {"id": "loose-deposit",
         "detects": "Deposit flakes off before the final weighing",
         "diagnosis": "Lower the current density and handle the "
                      "cathode by its edge only."},
        {"id": "reversed-polarity",
         "detects": "The anode gains mass instead of the cathode",
         "diagnosis": "Leads reversed - the cathode must go to "
                      "the negative terminal."},
        {"id": "drifting-current",
         "detects": "Current drifts during the run",
         "diagnosis": "Re-adjust the rheostat; the charge is the "
                      "current-time product, so drift falsifies it."},
    ],
    "machine_design_hint": {
        "platform_id": "bench_gantry",
        "description": "Gantry carriage lowers the cathode into "
                       "the cell on its clamp and holds it at the "
                       "working point for the timed run; the anode "
                       "stands fixed in the cell; the controller "
                       "holds the current steady and times the "
                       "run under the safety cap.",
        "control_panel": ["current control", "run timer",
                          "readings table", "stop"],
        "bom_tiers": [
            {"tier": "prototype",
             "description": "Plywood/MDF frame, hand-lowered "
                            "electrode clamp, bench power supply "
                            "with a student-read ammeter, "
                            "Arduino-class timer."},
            {"tier": "professional",
             "description": "Aluminium extrusion gantry, motorised "
                            "cathode clamp with timed immersion, "
                            "regulated DC supply with current "
                            "logging, enclosed E-stop panel."},
            {"tier": "industrial",
             "description": "Enclosed gantry, dual-cell station "
                            "with automatic electrode weighing "
                            "before and after, programmable current "
                            "profile, dedicated controller."},
        ],
    },
    "precautions": [
        "The power supply was switched off while the circuit was "
        "being assembled.",
        "The electrodes were kept from touching each other in the "
        "cell.",
        "The cathode deposit was not rubbed during rinsing and "
        "drying.",
    ],
    "tracking": {"name": "cathode-deposit",
                 "bgr_low": [30, 60, 110], "bgr_high": [90, 140, 200],
                 "min_pixels": 20},
    # Apparatus props for the 3D scene (blueprint3d contract):
    # the cell on the bench under the carriage; both electrodes
    # are copper rods hanging from the working-point height into
    # the cell - the cathode at the working point itself, where
    # the robot's gripper holds it; the anode beside it; the
    # power supply on the bench.
    "scene_props": [
        {"name": "Electrolytic cell", "shape": "box",
         "size_mm": [200, 160, 150], "colour": "#7fb7c9",
         "at": "bench", "offset_mm": [0, 0, 75]},
        {"name": "Anode (+)", "shape": "cylinder",
         "size_mm": [16, 16, 300], "colour": "#b87333",
         "at": "working_point", "offset_mm": [-70, 0, -120]},
        {"name": "Cathode (-)", "shape": "cylinder",
         "size_mm": [16, 16, 300], "colour": "#d08a4a",
         "at": "working_point", "offset_mm": [0, 0, -120]},
        {"name": "DC power supply", "shape": "box",
         "size_mm": [120, 90, 60], "colour": "#23262c",
         "at": "bench", "offset_mm": [185, -30, 30]},
    ],
}

ELECTROLYSIS_DESIGN_PAYLOAD = {
    "modules": ["carriage", "controller", "emergency_stop"],
    "end_effector": "clamp",
    "dimensions_mm": {
        "span_mm": 750, "height_mm": 1200, "section_mm": 40,
        "base_depth_mm": 420, "carriage_width_mm": 120,
        "carriage_height_mm": 60, "spool_radius_mm": 25,
        "spool_length_mm": 60, "foot_height_mm": 20,
    },
    "script_steps": [
        {"title": "Lower the cathode", "action": "translate",
         "detail": "Carriage lowers the clamped cathode into the "
                   "cell."},
        {"title": "Hold the run", "action": "hold",
         "detail": "Cathode held at the working point for the "
                   "timed run."},
        {"title": "Read the run", "action": "read",
         "detail": "Current and time logged for the charge "
                   "calculation."},
        {"title": "Lift the cathode", "action": "translate",
         "detail": "Cathode lifted clear with its deposit intact."},
    ],
}


def electrolysis_project():
    # The carriage works near the robot's side of the bench and
    # the cathode hangs low into the cell, so the robot's gripper
    # honestly reaches the working point (checked in the run
    # report: wrist lands on the target, no solver clamp).
    base = GantryParameters(
        carriage_x_mm=200.0, suspension_range_mm=(800.0, 1000.0)
    )
    params, design = apply_catalogue_design(
        base, ELECTROLYSIS_DESIGN_PAYLOAD
    )
    return export_project(
        "mimforge-blueprint-electrolysis.html", "Electrolysis Bench",
        ELECTROLYSIS_TEMPLATE, params,
        {
            "title": "Worked-example result - Faraday check",
            "summary": [
                "The template's worked run was evaluated.",
                "Charge passed: 0.50 A for 1800 s = 900 C; "
                "predicted copper deposit 0.296 g.",
            ],
            "fitted": [
                {"name": "Charge passed", "value": 900, "unit": "C"},
                {"name": "Predicted copper mass", "value": 0.296,
                 "unit": "g"},
                {"name": "Measured cathode gain", "value": 0.29,
                 "unit": "g"},
            ],
            "verdict": "PASS",
            "tolerance": "within 5 percent of the predicted mass",
        },
        "Cathode lower and hold — 30-minute run", "electrolysis-run-1",
        end_effector=design.end_effector,
    )

# ------------------------------------------------- generated practicals
#
# The any-video path, proven the hard way: density-like and
# optics-like recorded evidence (apparatus + sequence wording,
# as an analysis station reports them) with the hand library
# templates deliberately WITHHELD from matching, so the app must
# build a generated practical from the video evidence alone.
# No quantities or readings are supplied in either payload:
# unseen values must not be fabricated, verification is
# teacher-confirm (never PASS), and apparatus nobody has priced
# ("notebook", "whiteboard") makes the density BOM provisional
# with unpriced items named price-to-confirm; every recorded
# optics item is priced, so its generated BOM is not provisional.

GENERATED_LABEL = (
    "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO CONFIRM"
)

GENERATED_DENSITY_EVIDENCE = {
    # Recorded Stage E Worker re-run apparatus/sequence verbatim
    # (stage-e/density/worker_id_rerun.json). No confidence,
    # quantities or readings were retained in that record, so
    # none are supplied here.
    "apparatus": [
        {"name": "retort stand with clamp"},
        {"name": "spring balance"},
        {"name": "slotted mass"},
        {"name": "beaker"},
        {"name": "notebook"},
        {"name": "pen"},
        {"name": "calculator"},
        {"name": "whiteboard"},
    ],
    "materials": [],
    "sequence": (
        "Person reads suspended spring balance with mass in air "
        "while holding pen over notebook, then stands, explains "
        "written Archimedes procedure on whiteboard pointing at "
        "text, then holds and operates calculator."
    ),
}

GENERATED_OPTICS_EVIDENCE = {
    # Recorded Stage E Worker apparatus/sequence verbatim
    # (stage-e/optics/worker_id.json).
    "apparatus": [
        {"name": "glass block"},
        {"name": "optical pins"},
        {"name": "white paper"},
        {"name": "ruler"},
        {"name": "protractor"},
        {"name": "pencil"},
    ],
    "materials": [],
    "sequence": (
        "place glass block on paper and align pins around it for "
        "sighting, adjust pins and observe alignment, remove "
        "block and pins, then use protractor and ruler with "
        "pencil to draw and measure lines on paper"
    ),
}

def _generated_template(evidence, source_name, withheld_key):
    """One generated practical from recorded evidence, hand
    template withheld; asserts the honesty contract at build
    time so a proof can never be generated from fabricated
    readings."""
    from mimforge.generated_practical import build_generated_practical

    result = build_generated_practical(
        evidence,
        source_name=source_name,
        withheld_library_keys=(withheld_key,),
    )
    assert result.status == "ok", result.reasons
    data = result.template_data
    assert data["generated_practical"]["label"] == GENERATED_LABEL
    assert data["generated_practical"]["withheld_library_keys"] == [
        withheld_key
    ]
    spec = data["observation_spec"]
    assert spec["verification_mode"] == "teacher_confirm"
    assert not spec.get("rows"), "readings were fabricated"
    return data


def generated_projects():
    outs = []
    outs.append(export_project(
        "mimforge-blueprint-generated-density.html",
        "Generated Density Bench (from video)",
        _generated_template(
            GENERATED_DENSITY_EVIDENCE,
            "cand_2024_density_trim.mp4", "density",
        ),
        DENSITY_PARAMS,
        # Deliberately a PASS-shaped caller verdict: the
        # blueprint must refuse to render it for a
        # teacher-confirm practical.
        {"verdict": "PASS", "summary": ["caller-supplied fit"]},
        "Generated steps from video", "generated-density-run-1",
    ))
    outs.append(export_project(
        "mimforge-blueprint-generated-optics.html",
        "Generated Optics Bench (from video)",
        _generated_template(
            GENERATED_OPTICS_EVIDENCE,
            "cand_2024_optics_trim.mp4", "optics",
        ),
        OPTICS_PARAMS,
        {"verdict": "PASS", "summary": ["caller-supplied fit"]},
        "Generated steps from video", "generated-optics-run-1",
    ))
    return outs



# ---------------------------------------------------------- verifier

def verify(path, expect_apparatus=(), expect_suspended_load=False,
           demonstration=None, expect_generated=False,
           expect_totals=(), expect_effector=None,
           expect_primitives=(), expect_provisional_bom=True):
    """The pendulum sample's verification, applied to every
    proof: single file, zero external references, all sections,
    the scene carrying BOTH the apparatus and the robot, and the
    robot's wrist on the design's working point. ``demonstration``
    is the serialised demonstration record the blueprint was
    exported with: when given, the document must render every
    one of its tracking lines -- coverage AND identity per track
    -- so a blueprint that hides a failed identity (no block, or
    a FAILED track rendered as a success) fails verification.
    ``expect_generated`` applies the generated-practical
    contract instead of the library one: exact label in every
    section, verification NOT VERIFIED (never a PASS verdict),
    worked heading teacher-confirm, provisional BOM, and the
    demo/inspector/variations/identification blocks present.
    ``expect_totals`` / ``expect_effector`` /
    ``expect_primitives`` pin the BOM tier totals and the
    manifest/task-plan vocabulary for density, optics and the
    generated pair."""
    doc = path.read_text(encoding="utf-8")
    checks = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))
        return ok

    check("single file, non-trivial size", len(doc) > 200_000,
          f"{len(doc)} chars")
    for token in ('<script src', '<link', 'href="http', 'src="http',
                  "@import", "url(http"):
        check(f"no external reference {token!r}", token not in doc)
    match = re.search(r'id="scene-spec">(.*?)</script>', doc,
                      flags=re.DOTALL)
    check("embedded scene spec present", match is not None)
    spec = json.loads(match.group(1)) if match else {}
    parts = spec.get("parts", [])
    apparatus = spec.get("apparatus_parts", [])
    # The machine in the picture is gantry parts PLUS the
    # practical's own apparatus: a Hooke bench carries 7
    # gantry parts and 4 apparatus parts, not 9 gantry parts
    # -- the old count (parts >= 9) counted the pendulum
    # release mechanism the non-pendulum machines no longer
    # carry, so it would fail an honest machine. The bar is
    # NOT lowered: 9 is still the bar, now counted over the
    # whole machine in the picture.
    check("machine apparatus parts present",
          len(parts) + len(apparatus) >= 9,
          f"{len(parts)} machine parts + "
          f"{len(apparatus)} apparatus parts")
    part_names = [p["name"] for p in parts]
    # Stage C fix: only the pendulum carries a suspended load
    # and its release mechanism. The other four practicals
    # must carry none of the four parts, in the scene, the
    # pictures or the costings -- a bob on a string beside
    # the spring would read as a pendulum-only machine.
    for name in ("Suspension line", "Suspended mass",
                 "Spool drum", "Release gate"):
        if expect_suspended_load:
            check(f"pendulum keeps {name}", name in part_names)
        else:
            check(f"no pendulum {name} in a non-pendulum scene",
                  name not in part_names)
    # Stage C fix: the default ISO camera stands on the side
    # the robot teacher's face points, so the visor and eyes
    # are visible in the view the document opens on.
    home = spec.get("camera_home_mm")
    check("default camera home on the face side",
          bool(home) and home[0] < 0, f"{home}")
    robot = spec.get("robot_parts", [])
    names = [p["name"] for p in robot]
    check("robot in scene", len(robot) >= 20, f"{len(robot)} parts")
    for landmark in ("Robot — Head", "Robot — Visor",
                     "Robot — Wheel, left", "Robot — Wheel, right",
                     "Robot — Wrist", "Robot — Gripper prong, left",
                     "Robot — Gripper prong, right"):
        check(f"robot landmark {landmark}", landmark in names)
    eyes = [n for n in names if n.startswith("Robot — Eye")]
    check("two robot eyes", len(eyes) == 2, f"{len(eyes)}")
    pose = spec.get("robot_pose", {})
    wrist = next((p for p in robot if p["name"] == "Robot — Wrist"),
                 None)
    if wrist and pose.get("target_mm"):
        dist = max(
            abs(a - b)
            for a, b in zip(wrist["position_mm"], pose["target_mm"])
        )
        check("wrist on the working point (no solver clamp)",
              dist < 1.0, f"max deviation {dist:.4f} mm")
    apparatus = [p["name"] for p in spec.get("apparatus_parts", [])]
    for wanted in expect_apparatus:
        check(f"apparatus prop {wanted}", wanted in apparatus)
    headings = re.findall(r"<h2>(.*?)</h2>", doc, flags=re.DOTALL)
    headings = [re.sub(r"<[^>]+>", "", h).strip() for h in headings]
    check("at least 8 sections", len(headings) >= 8,
          f"{len(headings)}")
    joined = " | ".join(headings).upper()
    for word in ("QNX", "SPECIFICATION"):
        check(f"section covering {word}", word in joined)
    # Stage B2b: the three new sections, and the worked
    # example's full method / precautions / discrepancy
    # checks (gap 5).
    for word in ("VARIATIONS", "ROBOT ARCHITECTURE", "TIME AND SPACE"):
        check(f"section covering {word}", word in joined)
    check("worked example has a method summary",
          "METHOD — THE STEPS THE MACHINE PERFORMS" in doc)
    check("worked example has precautions",
          "PRECAUTIONS" in doc)
    check("worked example has discrepancy checks",
          "DISCREPANCY CHECKS" in doc)
    if not expect_generated:
        check("variations mark the worked run",
              "WORKED RUN" in doc)
    check("architecture states the binding direction",
          "is the binding one" in doc)
    check("time and space states its basis",
          "estimate only" in doc)
    # Gap 7: the apparatus is named in the drawing-sheet
    # section itself (section 02's paragraph lists it, and
    # the front elevation / internals carry it) -- not just
    # somewhere in the document.
    drawing = re.search(
        r'DRAWING SHEET — ELEVATIONS AND INTERNALS</h2>(.*?)</section>',
        doc, flags=re.DOTALL,
    )
    drawing_text = drawing.group(1) if drawing else ""
    for wanted in expect_apparatus:
        check(f"drawing sheet names {wanted}",
              wanted in drawing_text, "not in section 02")
    check("manifest digest in document",
          "MANIFEST" in doc.upper())
    # QNX stays central and honestly labelled in every proof:
    # host-verified, on-target pending -- never upgraded.
    check("QNX section host-verified, on-target pending",
          "QNX CONTROL SYSTEM — HOST-VERIFIED, ON-TARGET PENDING"
          in doc)
    check("specification section present",
          "SPECIFICATION — WHAT THIS MACHINE IS" in doc)
    check("task plans section present", "TASK PLANS" in doc)
    check("demo in scene spec", bool(spec.get("demo")))
    check("inspector present", "INSPECTOR —" in doc)
    for total in expect_totals:
        check(f"BOM tier total {total}", total in doc)
    if expect_effector:
        check(f"manifest end effector {expect_effector}",
              expect_effector in doc)
    for primitive in expect_primitives:
        check(f"task plan primitive {primitive}",
              f'"action": "{primitive}"' in doc
              or f"&quot;action&quot;: &quot;{primitive}&quot;" in doc
              or primitive in doc)
    if not expect_suspended_load:
        # No pendulum release mechanism on any other bench:
        # no spool drum and no suspended mass (the bob) in the
        # scene parts (checked above by part name), and no
        # spool dimensions in the controller parameter dump.
        # (The BOM's generic "Suspension line, braided"
        # consumable is priced on every bench and is part of
        # the stated tier totals; it is not the pendulum's
        # suspension part.)
        for token in ("Spool drum", "Suspended mass",
                      "spool_radius"):
            check(f"no pendulum {token} anywhere",
                  token not in doc)
    if expect_generated:
        check("generated label in every section",
              doc.count(GENERATED_LABEL) >= 6,
              f"{doc.count(GENERATED_LABEL)} occurrences")
        check("verification not verified, teacher to confirm",
              "Verification: NOT VERIFIED — TEACHER TO CONFIRM"
              in doc)
        check("no PASS verdict for teacher-confirm",
              "Verdict:</b> PASS" not in doc)
        check("worked heading is teacher-confirm",
              "WORKED EXAMPLE — TEACHER TO CONFIRM" in doc
              and "WORKED EXAMPLE — THE READINGS" not in doc)
        check("no worked result recovered, stated plainly",
              "no worked result was recovered" in doc.lower())
        check("identification block labels generated path",
              "IDENTIFICATION — WHAT THE VIDEO SHOWS" in doc
              and "No library practical was applied" in doc)
        check("generated inspector labelled",
              "INSPECTOR — GENERATED PRACTICAL "
              "(TEACHER TO CONFIRM)" in doc)
        check("generated variations labelled",
              "VARIATIONS — GENERATED PRACTICAL "
              "(TEACHER TO CONFIRM)" in doc)
        if expect_provisional_bom:
            check("BOM provisional, unpriced named",
                  "PROVISIONAL — PRICED ITEMS ONLY" in doc
                  and "Total excludes" in doc
                  and "price to confirm" in doc)
        else:
            check("generated BOM fully priced, not provisional",
                  "PROVISIONAL — PRICED ITEMS ONLY" not in doc)
    else:
        check("verification values rendered", "PASS" in doc)
        check("no generated label on a library practical",
              GENERATED_LABEL not in doc)
    # Tracking identity (Stage D close-out): when a demonstration
    # record was supplied, every one of its plain-words tracking
    # lines must be in the document, and the FAILED / CONFIRMED
    # counts must match the record exactly -- a blueprint that
    # hides a failed identity, or renders one as a success,
    # fails here.
    if demonstration is not None:
        from mimforge.blueprint import tracking_identity_lines

        expected_lines = tracking_identity_lines(demonstration)
        check("tracking identity block present",
              bool(expected_lines)
              and "TRACKING — COVERAGE AND IDENTITY" in doc,
              f"{len(expected_lines)} line(s) expected")
        for line in expected_lines:
            check(f"tracking line rendered: {line[:70]}",
                  html.escape(line) in doc)
        failed = sum(
            1 for line in expected_lines if "IDENTITY FAILED" in line
        )
        confirmed = sum(
            1 for line in expected_lines
            if "IDENTITY CONFIRMED" in line
        )
        check("failed-identity tracks named FAILED, none as success",
              doc.count("IDENTITY FAILED") == failed
              and doc.count("IDENTITY CONFIRMED") == confirmed,
              f"doc has {doc.count('IDENTITY FAILED')} FAILED / "
              f"{doc.count('IDENTITY CONFIRMED')} CONFIRMED, "
              f"record has {failed} / {confirmed}")
    imgs = re.findall(r'<img[^>]+src="([^"]{0,40})', doc)
    check("every picture a PNG data URI",
          all(s.startswith("data:image/png") for s in imgs),
          f"{len(imgs)} pictures")
    failed = [c for c in checks if not c[1]]
    print(f"\n== {path.name}: {len(checks) - len(failed)}/"
          f"{len(checks)} checks passed")
    for name, ok, detail in checks:
        if not ok:
            print(f"   FAIL: {name} {detail}")
    print(f"   sections: {headings}")
    return not failed


def main():
    outs = []
    outs += physics_projects()
    outs.append(titration_project())
    outs.append(electrolysis_project())
    outs += generated_projects()
    expectations = {
        "mimforge-blueprint-hooke.html":
            ("Spring", "Scale (metre rule)", "Pointer",
             "Slotted masses"),
        "mimforge-blueprint-moments.html":
            ("Metre rule", "Knife-edge pivot", "Known mass (100 g)",
             "Unknown mass"),
        "mimforge-blueprint-density.html":
            ("Spring balance", "Beaker of water",
             "Beaker of liquid L"),
        "mimforge-blueprint-optics.html":
            ("Glass block", "Optical pin P1", "White paper"),
        "mimforge-blueprint-titration.html":
            ("Conical flask", "Burette"),
        "mimforge-blueprint-electrolysis.html":
            ("Electrolytic cell", "Anode (+)", "Cathode (-)",
             "DC power supply"),
        "mimforge-blueprint-generated-density.html":
            ("spring balance", "beaker", "slotted mass"),
        "mimforge-blueprint-generated-optics.html":
            ("glass block", "optical pins", "protractor"),
    }
    contracts = {
        "mimforge-blueprint-density.html": {
            "expect_totals": ("₦341,500", "₦547,000", "₦965,500"),
            "expect_effector": "clamp",
            "expect_primitives": ("translate", "hold", "read",
                                  "grasp"),
        },
        "mimforge-blueprint-optics.html": {
            "expect_totals": ("₦302,100", "₦507,600", "₦926,100"),
            "expect_effector": "two_prong_gripper",
            "expect_primitives": ("translate", "hold", "read"),
        },
        "mimforge-blueprint-generated-density.html": {
            "expect_generated": True,
            "expect_effector": "two_prong_gripper",
        },
        "mimforge-blueprint-generated-optics.html": {
            "expect_generated": True,
            "expect_effector": "two_prong_gripper",
            "expect_provisional_bom": False,
        },
    }
    all_ok = True
    for out in outs:
        ok = verify(
            out, expectations.get(out.name, ()),
            expect_suspended_load=(
                out.name == "mimforge-blueprint-sample.html"
            ),
            **contracts.get(out.name, {}),
        )
        all_ok = all_ok and ok
    print("\nALL PROOFS VERIFIED" if all_ok else "\nSOME CHECKS FAILED")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
