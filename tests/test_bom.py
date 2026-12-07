"""Phase 3.2 tests: tiered BOM (plan test T3.2)."""

import pytest

from mimforge.bom import TIERS, PartsDB, generate_bom
from mimforge.design import GantryParameters, build_gantry


def _design_part_ids() -> list[str]:
    return build_gantry(GantryParameters()).part_ids


def test_three_tier_totals_ordered_and_positive():
    db = PartsDB()
    totals = {tier: generate_bom(db, tier, _design_part_ids()).total_ngn for tier in TIERS}
    assert all(total > 0 for total in totals.values())
    assert totals["prototype"] < totals["professional"] < totals["industrial"]


def test_every_line_traces_to_cad_part_or_consumable():
    db = PartsDB()
    for tier in TIERS:
        bom = generate_bom(db, tier, _design_part_ids())
        assert bom.untraced_lines() == []
        assert all(
            line.trace.startswith(("cad:", "consumable:"))
            for line in bom.lines
        )


def test_price_change_updates_every_tier_total():
    db = PartsDB()
    before = {tier: generate_bom(db, tier, _design_part_ids()).total_ngn for tier in TIERS}
    db.set_price("fasteners", 6000)  # shared consumable, all three tiers
    after = {tier: generate_bom(db, tier, _design_part_ids()).total_ngn for tier in TIERS}
    for tier in TIERS:
        assert after[tier] == before[tier] + 1000


def test_missing_cad_coverage_is_an_error():
    db = PartsDB()
    # Drop the sensor lines: the sensor bracket then has no BOM line.
    db.parts = {
        pid: part
        for pid, part in db.parts.items()
        if not pid.startswith("sensor_")
    }
    with pytest.raises(ValueError, match="sensor_bracket"):
        generate_bom(db, "prototype", _design_part_ids())


def test_parts_db_json_round_trip(tmp_path):
    db = PartsDB()
    db.set_price("fasteners", 6000)
    path = db.save(tmp_path / "parts.json")
    reloaded = PartsDB.load(path)
    assert reloaded.parts["fasteners"].unit_price_ngn == 6000
    assert generate_bom(reloaded, "prototype", _design_part_ids()).total_ngn == (
        generate_bom(db, "prototype", _design_part_ids()).total_ngn
    )


def test_unknown_tier_and_part_rejected():
    db = PartsDB()
    with pytest.raises(ValueError):
        generate_bom(db, "deluxe", _design_part_ids())
    with pytest.raises(KeyError):
        db.set_price("no-such-part", 100)
    with pytest.raises(ValueError):
        db.set_price("fasteners", -5)


# ------------------------------------------------- gap 3: apparatus + robot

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
from mimforge.bom import apparatus_keys_for_template  # noqa: E402
from mimforge.robot_model import ROBOT_PART_NAMES  # noqa: E402
from mimforge.templates import load_template_data  # noqa: E402
from mimforge.visuals import robot_layout, solve_robot_pose  # noqa: E402
from mimforge.robot_model import robot_parts_3d  # noqa: E402


def _full_bom(template_data, tier):
    db = PartsDB()
    return generate_bom(
        db,
        tier,
        _design_part_ids(),
        apparatus_keys=apparatus_keys_for_template(template_data),
        include_robot=True,
    )


def test_robot_price_lines_cover_all_27_named_parts():
    # The priced robot assemblies cover exactly the figure's
    # own part names -- no robot part is silently free.
    layout = robot_layout(GantryParameters())
    pose = solve_robot_pose(layout, (0.0, 0.0, 0.6), 0.15, "hold")
    figure_names = {
        part["name"][len("Robot — "):]
        for part in robot_parts_3d(layout, pose)
    }
    assert figure_names == set(ROBOT_PART_NAMES)
    assert len(ROBOT_PART_NAMES) == 27
    bom = generate_bom(PartsDB(), "prototype", _design_part_ids(),
                       include_robot=True)
    covered = set()
    for line in bom.lines:
        part = PartsDB().parts[line.part_id]
        covered.update(part.robot_part_names)
    assert covered == set(ROBOT_PART_NAMES)


def test_full_bom_totals_differ_per_practical():
    # The old fault: every practical cost exactly
    # 69,500 / 159,000 / 359,500. The machine in the picture
    # is priced whole now, so the totals differ.
    templates = {
        name: load_template_data(name)
        for name in ("pendulum", "hooke", "moments")
    }
    templates["titration"] = proofgen.TITRATION_TEMPLATE
    templates["electrolysis"] = proofgen.ELECTROLYSIS_TEMPLATE
    for tier in TIERS:
        totals = {
            name: _full_bom(template, tier).total_ngn
            for name, template in templates.items()
        }
        assert len(set(totals.values())) == len(totals), totals
    # And the tiers still order within each practical.
    for name, template in templates.items():
        tier_totals = [
            _full_bom(template, tier).total_ngn for tier in TIERS
        ]
        assert tier_totals[0] < tier_totals[1] < tier_totals[2]
    proto = {
        name: _full_bom(template, "prototype").total_ngn
        for name, template in templates.items()
    }
    assert proto["hooke"] == 244500
    assert proto["moments"] == 225500
    assert proto["pendulum"] == 238500
    assert proto["titration"] == 257500
    assert proto["electrolysis"] == 277500


def test_full_bom_has_robot_and_apparatus_lines():
    bom = _full_bom(load_template_data("hooke"), "prototype")
    traces = [line.trace for line in bom.lines]
    assert any(t.startswith("robot:") for t in traces)
    assert any(t.startswith("apparatus:") for t in traces)
    names = [line.name for line in bom.lines]
    assert any("Spiral spring" in n for n in names)
    assert any("Slotted masses" in n for n in names)
    assert any("Robot wheeled base" in n for n in names)
    assert bom.untraced_lines() == []


def test_gantry_only_call_is_unchanged():
    # The historical call prices the gantry alone, so every
    # existing total still holds.
    totals = {
        tier: generate_bom(PartsDB(), tier, _design_part_ids()).total_ngn
        for tier in TIERS
    }
    assert totals == {
        "prototype": 69500,
        "professional": 159000,
        "industrial": 359500,
    }


def test_unknown_apparatus_key_is_refused_not_dropped():
    with pytest.raises(ValueError, match="apparatus items with no BOM line"):
        generate_bom(
            PartsDB(), "prototype", _design_part_ids(),
            apparatus_keys=["no such apparatus"],
        )


def test_apparatus_and_robot_parts_survive_a_json_round_trip(tmp_path):
    db = PartsDB()
    path = db.save(tmp_path / "parts.json")
    reloaded = PartsDB.load(path)
    assert reloaded.parts["app_burette_prot"].apparatus_key == "burette"
    assert reloaded.parts["robot_base_prot"].robot_part_names == (
        "Wheel, left", "Wheel, right", "Base deck", "Pedestal column",
    )
    assert generate_bom(
        reloaded, "prototype", _design_part_ids(),
        apparatus_keys=["burette"], include_robot=True,
    ).total_ngn == generate_bom(
        db, "prototype", _design_part_ids(),
        apparatus_keys=["burette"], include_robot=True,
    ).total_ngn
