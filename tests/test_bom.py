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


# ------------------------------------- density / optics / generated

from mimforge.bom import (  # noqa: E402
    apparatus_items_for_template,
    apparatus_quantities_for_template,
    bom_to_dict,
    generate_bom_for_template,
)


def _no_spool_part_ids():
    return build_gantry(
        GantryParameters(), include_suspended_load=False
    ).part_ids


def _apparatus_line(bom, key):
    return next(line for line in bom.lines if line.apparatus_key == key)


def test_density_apparatus_is_priced_exactly_with_quantities():
    # Every density apparatus key prices, at every tier; the
    # two beakers multiply, and the set of five solids is one
    # set line covering quantity 5 (S3 is the slotted mass on
    # its own line, never charged twice).
    data = load_template_data("density")
    assert apparatus_quantities_for_template(data)["beaker"] == 2
    assert apparatus_quantities_for_template(data)["solid s"] == 5
    for tier in TIERS:
        bom = generate_bom_for_template(
            PartsDB(), tier, _no_spool_part_ids(), data,
            include_robot=True,
        )
        keys = {line.apparatus_key for line in bom.lines if line.apparatus_key}
        assert keys == {
            "retort stand with clamp", "spring balance",
            "slotted mass", "solid s", "beaker", "water",
            "liquid l", "thread", "marker disc",
        }
        beaker = _apparatus_line(bom, "beaker")
        assert (beaker.quantity, beaker.apparatus_quantity) == (2, 2)
        assert beaker.line_total_ngn == 2 * beaker.unit_price_ngn == 10000
        solids = _apparatus_line(bom, "solid s")
        assert (solids.quantity, solids.apparatus_quantity) == (1, 5)
        assert "set of five" in solids.name
        assert not bom.is_provisional and bom.total_note == ""
    totals = {
        tier: generate_bom_for_template(
            PartsDB(), tier, _no_spool_part_ids(), data,
            include_robot=True,
        ).total_ngn
        for tier in TIERS
    }
    assert totals == {
        "prototype": 259500,
        "professional": 424000,
        "industrial": 772500,
    }


def test_optics_apparatus_is_priced_exactly_with_quantities():
    # The four optical pins are one pack covering quantity 4;
    # five pins would buy two packs (whole sets, rounding up).
    data = load_template_data("optics")
    bom = generate_bom_for_template(
        PartsDB(), "prototype", _no_spool_part_ids(), data,
        include_robot=True,
    )
    keys = {line.apparatus_key for line in bom.lines if line.apparatus_key}
    assert keys == {
        "glass block", "optical pins", "white paper", "ruler",
        "protractor", "pencil",
    }
    pins = _apparatus_line(bom, "optical pins")
    assert (pins.quantity, pins.apparatus_quantity) == (1, 4)
    assert pins.line_total_ngn == 2000
    five = generate_bom(
        PartsDB(), "prototype", _no_spool_part_ids(),
        apparatus_keys=["optical pins"],
        apparatus_quantities={"optical pins": 5},
    )
    assert _apparatus_line(five, "optical pins").quantity == 2
    totals = {
        tier: generate_bom_for_template(
            PartsDB(), tier, _no_spool_part_ids(), data,
            include_robot=True,
        ).total_ngn
        for tier in TIERS
    }
    assert totals == {
        "prototype": 220100,
        "professional": 384600,
        "industrial": 733100,
    }


def test_quantity_support_preserves_existing_set_totals():
    # Rationale: quantity awareness must not reprice the
    # library practicals that already had quantities. The
    # moments thread loops are a pair covering quantity 2, so
    # the line still prices once and the moments total holds.
    data = load_template_data("moments")
    items = {i["key"]: i for i in apparatus_items_for_template(data)}
    assert items["thread loops"]["quantity"] == 2
    bom = generate_bom_for_template(
        PartsDB(), "prototype", _no_spool_part_ids(), data,
        include_robot=True,
    )
    loops = _apparatus_line(bom, "thread loops")
    assert (loops.quantity, loops.apparatus_quantity) == (1, 2)
    assert loops.line_total_ngn == 1000
    assert bom.total_ngn == 218500
    # A repeated key asks for that many singly-priced items.
    repeated = generate_bom(
        PartsDB(), "prototype", _no_spool_part_ids(),
        apparatus_keys=["beaker", "beaker"],
    )
    assert _apparatus_line(repeated, "beaker").quantity == 2


def test_generated_unpriced_apparatus_is_provisional_not_refused():
    # Arbitrary generated apparatus must not crash the BOM:
    # the unpriced item is a labelled price-to-confirm line
    # excluded from the total, and the exclusion travels in
    # the metadata a blueprint renders.
    data = {
        "template_id": "generated-widget-1",
        "generated_practical": {"label": "generated"},
        "practical": {
            "title": "Widget practical",
            "apparatus": [
                {"name": "beaker", "quantity": 2},
                {"name": "mystery widget", "quantity": 3},
            ],
        },
    }
    bom = generate_bom_for_template(
        PartsDB(), "prototype", _no_spool_part_ids(), data,
        include_robot=True,
    )
    widget = _apparatus_line(bom, "mystery widget")
    assert widget.is_unpriced
    assert widget.quantity == 3
    assert widget.unit_price_ngn == 0 and widget.line_total_ngn == 0
    assert "price to confirm" in widget.name
    assert bom.is_provisional
    assert bom.unpriced_apparatus == ["mystery widget"]
    assert "excludes 1 unpriced apparatus item" in bom.total_note
    assert "mystery widget" in bom.total_note
    # The priced total is gantry + robot + two beakers only.
    assert bom.total_ngn == bom.priced_total_ngn == 210500
    stored = bom_to_dict(bom)
    assert stored["is_provisional"] is True
    assert stored["unpriced_apparatus"] == ["mystery widget"]
    assert stored["total_note"] == bom.total_note
    line = next(
        row for row in stored["lines"]
        if row["apparatus_key"] == "mystery widget"
    )
    assert line["price_status"] == "unpriced"
    assert line["apparatus_quantity"] == 3


def test_known_template_missing_price_stays_a_refusal():
    # The generated relaxation never leaks into library
    # templates: an unpriced key without the generated flag
    # is still refused rather than silently short.
    data = load_template_data("density")
    data["practical"]["apparatus"].append(
        {"name": "mystery widget", "quantity": 1}
    )
    with pytest.raises(ValueError, match="apparatus items with no BOM line"):
        generate_bom_for_template(
            PartsDB(), "prototype", _no_spool_part_ids(), data,
            include_robot=True,
        )
