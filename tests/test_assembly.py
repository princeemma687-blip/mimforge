"""Stage 3 assembly engine: the coupling sequence is generated
from the design + the parts database, and it is buildable by
construction.

Pins:
- the platform assembly table covers every designed part exactly
  once, with orders 1..N and only approaches the views animate;
- validation refuses a table that fits a part before its supports
  (the sequence can never ask a builder to bolt a beam to air);
- every step's card lines are the selected tier's BOM lines for
  that part, at the BOM's own prices -- a tier switch re-prices
  the cards, and the plan total is the tier BOM's total;
- fasteners come from the parts database's fasteners line;
- narration attaches through the Stage 2 speech layer with its
  plain-words label (a fake engine stands in for the voices).
"""

from __future__ import annotations

import dataclasses
import io
import wave

import pytest

from mimforge import speech
from mimforge.assembly import (
    build_assembly_plan,
    narrate_assembly_steps,
    validate_assembly,
)
from mimforge.bom import TIERS, PartsDB, generate_bom
from mimforge.design import (
    ASSEMBLY_TABLE,
    GantryParameters,
    build_gantry,
)

PARAMS = GantryParameters()


def _design():
    return build_gantry(PARAMS)


# ------------------------------------------------------------------ table


def test_table_covers_the_design_exactly_once():
    validate_assembly(_design())  # must not raise
    table_ids = [entry.part_id for entry in ASSEMBLY_TABLE]
    assert sorted(table_ids) == sorted(_design().part_ids)
    assert len(table_ids) == len(set(table_ids)) == 9
    assert sorted(e.order for e in ASSEMBLY_TABLE) == list(range(1, 10))


def test_sequence_is_buildable_by_construction():
    placed: set[str] = set()
    for entry in sorted(ASSEMBLY_TABLE, key=lambda e: e.order):
        assert all(req in placed for req in entry.requires), (
            f"{entry.part_id} is fitted before {entry.requires}"
        )
        placed.add(entry.part_id)


def test_validate_rejects_a_part_fitted_before_its_supports():
    swapped = []
    for entry in ASSEMBLY_TABLE:
        if entry.part_id == "top_beam":
            swapped.append(dataclasses.replace(entry, order=3))
        elif entry.part_id == "upright_left":
            swapped.append(dataclasses.replace(entry, order=5))
        else:
            swapped.append(entry)
    with pytest.raises(ValueError, match="before its supports"):
        validate_assembly(_design(), tuple(swapped))


def test_validate_rejects_a_missing_part():
    table = tuple(
        e for e in ASSEMBLY_TABLE if e.part_id != "sensor_bracket"
    )
    with pytest.raises(ValueError, match="never fits"):
        validate_assembly(_design(), table)


def test_validate_rejects_an_unknown_approach():
    table = tuple(
        dataclasses.replace(e, approach="teleport")
        if e.part_id == "carriage"
        else e
        for e in ASSEMBLY_TABLE
    )
    with pytest.raises(ValueError, match="unknown approach"):
        validate_assembly(_design(), table)


# ------------------------------------------------------------------- plan


def test_plan_steps_follow_the_pattern():
    plan = build_assembly_plan(PARAMS, "prototype")
    assert len(plan.steps) == 9
    for i, step in enumerate(plan.steps, start=1):
        assert step.index == i and step.total == 9
        assert step.text.startswith(f"Step {i} of 9: ")
        assert "You need: " in step.text
        assert step.narration.startswith(f"Step {i} of 9.")
        assert step.approach_text in step.narration


def test_step_cards_match_the_bom_for_every_tier():
    db = PartsDB()
    design = _design()
    for tier in TIERS:
        bom = generate_bom(db, tier, design.part_ids)
        plan = build_assembly_plan(PARAMS, tier, db=db, design=design)
        assert plan.total_ngn == bom.total_ngn
        bom_by_id = {line.part_id: line for line in bom.lines}
        union: set[str] = set()
        for step in plan.steps:
            assert step.bom_lines, f"step {step.part_id} has no materials"
            for line in step.bom_lines:
                union.add(line.part_id)
                expected = bom_by_id[line.part_id]
                assert line.unit_price_ngn == expected.unit_price_ngn
                assert line.line_total_ngn == expected.line_total_ngn
                # The line must genuinely trace to this step's part.
                assert step.part_id in db.parts[line.part_id].cad_part_ids
        cad_lines = {
            line.part_id
            for line in bom.lines
            if db.parts[line.part_id].cad_part_ids
        }
        assert union == cad_lines


def test_tier_switch_reprices_the_cards():
    proto = build_assembly_plan(PARAMS, "prototype")
    pro = build_assembly_plan(PARAMS, "professional")
    ind = build_assembly_plan(PARAMS, "industrial")
    assert (proto.total_ngn, pro.total_ngn, ind.total_ngn) == (
        69500,
        159000,
        359500,
    )
    carriage_proto = proto.step_for_part("carriage")
    carriage_pro = pro.step_for_part("carriage")
    assert carriage_proto.bom_lines[0].unit_price_ngn == 4500
    assert carriage_pro.bom_lines[0].unit_price_ngn == 22000


def test_fasteners_come_from_the_kit_line():
    plan = build_assembly_plan(PARAMS, "prototype")
    total_pieces = 0
    for step in plan.steps:
        if step.fastener_count:
            assert [line.part_id for line in step.fastener_lines] == [
                "fasteners"
            ]
            total_pieces += step.fastener_count
        else:
            assert step.fastener_lines == []
    assert total_pieces == sum(e.fastener_count for e in ASSEMBLY_TABLE) == 19


def test_the_pair_line_is_shared_and_marked():
    plan = build_assembly_plan(PARAMS, "prototype")
    left = plan.step_for_part("upright_left")
    right = plan.step_for_part("upright_right")
    assert left.shared and right.shared
    assert left.bom_lines[0].part_id == right.bom_lines[0].part_id
    assert "one purchase covers both" in left.need_text
    # ... and the plan total still counts the pair once.
    db = PartsDB()
    bom = generate_bom(db, "prototype", _design().part_ids)
    assert plan.total_ngn == bom.total_ngn


# --------------------------------------------------------------- narration


class _FakeEngine:
    id = "fake-engine"
    voice = "fake"

    def synthesize(self, text: str):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b"\x40\x1f" * 2205)  # 0.1 s of tone
        return buffer.getvalue(), 0.1


def test_narration_attaches_labelled_audio(monkeypatch, tmp_path):
    monkeypatch.setattr(speech, "default_engine", lambda: _FakeEngine())
    plan = build_assembly_plan(PARAMS, "prototype")
    report = narrate_assembly_steps(plan)
    assert report.ai_steps == 9
    for step in plan.steps:
        assert step.audio is not None
        assert step.audio.label == speech.AI_VOICE_LABEL
        assert step.audio.source == "ai"


# ------------------------------------------------- gap 2: apparatus steps

import sys
from pathlib import Path

sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[2]
        / "goals"
        / "hackathon-and-competition-planning"
        / "hidden_files"
    ),
)

import gen_proof_blueprints as proofgen  # noqa: E402
from mimforge.templates import load_template_data  # noqa: E402


def test_apparatus_steps_follow_the_gantry_nine():
    # The old fault: a titration build fitted a spool drum and
    # a release gate and never mentioned the burette.
    plan = build_assembly_plan(
        PARAMS, "prototype",
        template_data=proofgen.TITRATION_TEMPLATE,
    )
    assert len(plan.steps) == 9 + 6  # six fitted apparatus items
    assert [s.index for s in plan.steps] == list(range(1, 16))
    gantry = [s.part_id for s in plan.steps[:9]]
    assert gantry == [e.part_id for e in ASSEMBLY_TABLE]
    apparatus = [s.part_name for s in plan.steps[9:]]
    assert "burette" in apparatus
    assert "conical flask" in apparatus
    assert "white tile" in apparatus
    # Reagents are bought, not fitted: no step for them.
    assert "standard hydrochloric acid" not in apparatus
    assert "phenolphthalein indicator" not in apparatus
    for step in plan.steps[9:]:
        assert step.bom_lines, f"{step.part_id} has no materials"
        assert step.text.startswith(f"Step {step.index} of 15: ")


def test_electrolysis_steps_fit_the_cell_and_electrodes():
    plan = build_assembly_plan(
        PARAMS, "prototype",
        template_data=proofgen.ELECTROLYSIS_TEMPLATE,
    )
    apparatus = [s.part_name for s in plan.steps[9:]]
    assert "electrolytic cell (beaker)" in apparatus
    assert "copper anode" in apparatus
    assert "copper cathode" in apparatus
    assert "DC power supply" in apparatus
    assert "copper(II) sulfate solution" not in apparatus
    assert len(plan.steps) == 9 + 7


def test_hooke_steps_fit_the_spring_and_rule():
    plan = build_assembly_plan(
        PARAMS, "prototype",
        template_data=load_template_data("hooke"),
    )
    apparatus = [s.part_name for s in plan.steps[9:]]
    assert "spiral spring" in apparatus
    assert "metre rule" in apparatus
    assert "slotted masses with hanger" in apparatus
    assert len(plan.steps) == 9 + 5


def test_plan_without_template_data_is_the_gantry_alone():
    plan = build_assembly_plan(PARAMS, "prototype")
    assert len(plan.steps) == 9
    assert plan.total_ngn == 69500


# ------------------------------------- density / optics / generated


def test_density_steps_fit_apparatus_not_consumables():
    # Water and liquid L are priced but not fitted; the
    # spring balance, both beakers (one step, quantity 2 on
    # its line), the solids set and the slotted mass fit.
    # No spool step appears even on the default flag: the
    # density template hangs no suspended load.
    plan = build_assembly_plan(
        PARAMS, "prototype",
        template_data=load_template_data("density"),
        end_effector="clamp",
    )
    part_ids = [s.part_id for s in plan.steps]
    assert "spool_drum" not in part_ids
    assert "release_gate" not in part_ids
    apparatus = [s.part_name for s in plan.steps if s.part_id.startswith("apparatus:")]
    assert apparatus == [
        "retort stand with clamp", "spring balance", "beaker",
        "thread", "marker disc", "solid S", "slotted mass",
    ]
    assert "water" not in apparatus
    assert "liquid L" not in apparatus
    beaker = plan.step_for_part("apparatus:beaker")
    assert beaker.bom_lines[0].quantity == 2
    assert plan.total_ngn == 259500
    assert not plan.is_provisional and plan.total_note == ""


def test_optics_steps_fit_block_and_pins_not_paper_or_pencil():
    plan = build_assembly_plan(
        PARAMS, "prototype",
        template_data=load_template_data("optics"),
        end_effector="two_prong_gripper",
    )
    part_ids = [s.part_id for s in plan.steps]
    assert "spool_drum" not in part_ids
    assert "release_gate" not in part_ids
    apparatus = [s.part_name for s in plan.steps if s.part_id.startswith("apparatus:")]
    assert set(apparatus) == {
        "glass block", "optical pins", "ruler", "protractor",
    }
    assert "white paper" not in apparatus
    assert "pencil" not in apparatus
    pins = plan.step_for_part("apparatus:optical pins")
    assert pins.bom_lines[0].apparatus_quantity == 4
    assert plan.total_ngn == 220100


def test_generated_assembly_survives_unpriced_and_consumables():
    # Unpriced generated apparatus still takes its fitting
    # step with a price-to-confirm line (never a ₦0 price);
    # a consumable-marked item takes no step; no spool step
    # appears for a gripper generated machine.
    data = {
        "template_id": "generated-widget-1",
        "generated_practical": {"label": "generated"},
        "practical": {
            "title": "Widget practical",
            "apparatus": [
                {"name": "mystery widget", "quantity": 2},
                {"name": "cleaning fluid", "quantity": 1,
                 "consumable": True},
                {"name": "beaker", "quantity": 2},
            ],
        },
        "steps": [
            {"order": 1, "narration": "Fit the mystery widget.",
             "apparatus_refs": ["mystery widget"]},
        ],
    }
    plan = build_assembly_plan(
        PARAMS, "prototype", template_data=data,
        end_effector="two_prong_gripper",
    )
    part_ids = [s.part_id for s in plan.steps]
    assert "spool_drum" not in part_ids
    assert "apparatus:cleaning fluid" not in part_ids
    widget = plan.step_for_part("apparatus:mystery widget")
    assert widget.bom_lines[0].is_unpriced
    assert "price to confirm" in widget.need_text
    assert "₦0" not in widget.need_text
    assert plan.is_provisional
    assert "mystery widget" in plan.total_note
