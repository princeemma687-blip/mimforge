"""Readings fix wave (2026-12-12 live re-run regressions).

2a -- s73 (quadrat) showed 0 readings live: the station
refused unitless counts and the builder parsed no readings
from the transcript, so counts the narration stated plainly
were lost. Genuine counts are now accepted as legitimate
unitless readings labelled as counts with their source
spans; a bare display number with no count context is
still refused; a mean of counts is shown only as derived.

2b -- new02 (Hooke) and new04 (titration) lost their own
readings to library substitution: the template's worked
values replaced them, and new04's internal PASS was
template arithmetic read as video verification. The
video's readings are now carried as the readings of
record, and template values are labelled as assumed
template values, never as recovered or video-verified.
"""

from __future__ import annotations

import copy

from mimforge.blueprint import _worked_example_html
from mimforge.generated_practical import build_generated_practical
from mimforge.library_readings import (
    apply_video_readings,
    video_readings_from_analysis,
)
from mimforge.templates import load_template_data
from mimforge.transcript_recovery import recover_transcript_values
from mimforge.worked_example import build_worked_example

S73_TRANSCRIPT = (
    "square. One, two three four five this one here is on "
    "the edge of the quadrat but because over half of the "
    "flower is within the quadrat or underneath the quadrat "
    "itself we will count that flower so that means there "
    "are six flowers in this quadrat. We would not count "
    "this daisy here because it is not over half in the "
    "quadrat so it does not count even if It is partially "
    "covered by the quadrat, it does not count unless at "
    "least half of That organism is within our one meter "
    "squared area Here are my results What I then need to "
    "do is find a mean average of daisies per meter squared "
    "For me this is seven daisies per meter squared"
)


def _s73_analysis(readings=None):
    return {
        "practical_title": "Estimating daisy population with a quadrat",
        "subject": "Biology",
        "apparatus": [{"name": "quadrat", "quantity": 1}],
        "materials": [{"name": "grass"}],
        "procedure_steps": [
            {
                "title": "Position quadrat on ground",
                "detail": "Place the quadrat frame flat on the grass.",
            },
            {
                "title": "Count individuals inside quadrat",
                "detail": "Count the daisy flowers inside the frame.",
                "effect": "population count for that sample position is obtained",
            },
        ],
        "measured_quantities": [
            {
                "name": "population within quadrat",
                "unit": "count",
                "role": "number of daisies counted inside quadrat",
            }
        ],
        "readings": readings or [],
        "confidence": {"overall": 0.75, "apparatus": 0.9},
    }


# ---------------------------------------------------------------- 2a counts


def test_s73_transcript_counts_recovered_labelled_with_spans():
    """The s73 narration states six flowers in the quadrat
    and a mean of seven daisies per metre squared: both are
    recovered, labelled as counts, each with its span; the
    mean is derived, never a plain reading."""
    found = recover_transcript_values(S73_TRANSCRIPT)
    counts = [r for r in found["readings"] if r["kind"] == "count"]
    by_value = {r["value"]: r for r in counts}
    assert by_value[6.0]["label"] == "count of flowers"
    assert by_value[6.0]["unit"] == "count"
    assert by_value[6.0]["span"] == "six flowers"
    assert not by_value[6.0].get("derived")
    assert by_value[7.0]["label"] == "mean count of daisies"
    assert by_value[7.0]["unit"] == "count"
    assert by_value[7.0]["span"] == "seven daisies"
    assert by_value[7.0]["derived"] is True
    # "one meter squared" is the quadrat area, not a length.
    areas = [r for r in found["readings"] if r["kind"] == "area"]
    assert [(r["value"], r["unit"]) for r in areas] == [(1.0, "m²")]


def test_s73_build_recovers_counts_from_transcript():
    """The live s73 analysis carried 0 readings (the station
    refused the unitless table counts). The builder now
    recovers the stated counts locally: 6 lands in the
    population column, the mean 7 is listed only as
    derived, and nothing is invented."""
    result = build_generated_practical(
        _s73_analysis(), transcript_text=S73_TRANSCRIPT
    )
    assert result.status == "ok", result.reasons
    by_name = {r["name"]: r for r in result.recovered_readings}
    assert by_name["count of flowers"]["value"] == 6.0
    assert by_name["count of flowers"]["unit"] == "count"
    assert by_name["count of flowers"]["span"] == "six flowers"
    assert "labelled as a count" in by_name["count of flowers"]["note"]
    spec = result.template_data["observation_spec"]
    assert spec["rows"] == [
        {"population_within_quadrat": 6.0, "area": 1.0}
    ]
    derived = {d["name"]: d for d in spec["derived_quantities"]}
    assert derived["mean count of daisies"]["value"] == 7.0
    assert derived["mean count of daisies"]["unit"] == "count"
    # The mean is never a plain table row.
    assert all(
        7.0 not in row.values() for row in spec["rows"]
    )
    flags = result.template_data["generated_practical"]["reading_flags"]
    assert "count of flowers" in flags["count_readings"]
    assert flags["dropped_bare_display_readings"] == []
    assert "labelled as counts" in spec["precision_notes"]


def test_s73_blueprint_quotes_count_source_spans():
    """The rendered worked-example section quotes each
    count's source span (the precision notes reach the
    page -- a variable shadowing once hid every
    worked-example note behind a literal "[]")."""
    result = build_generated_practical(
        _s73_analysis(), transcript_text=S73_TRANSCRIPT
    )
    html = _worked_example_html(result.template_data)
    assert "six flowers" in html
    assert "seven daisies" in html
    assert "count of flowers = 6" in html
    assert "[]" not in html


def test_bare_display_number_still_refused():
    """A lone display number with no count context is still
    not a reading -- in the transcript and in the analysis."""
    found = recover_transcript_values(
        "The screen shows 42. The display reads 1 / 2.5 / 0."
    )
    assert found["readings"] == []

    result = build_generated_practical(
        _s73_analysis(
            readings=[
                {
                    "label": "display",
                    "value": 42,
                    "unit": "",
                    "source": "seen",
                },
                {
                    "label": "sewing machine display left value",
                    "value": 1,
                    "unit": "",
                    "source": "seen",
                },
            ]
        ),
        transcript_text="The screen shows 42.",
    )
    assert result.status == "ok", result.reasons
    assert result.recovered_readings == ()
    flags = result.template_data["generated_practical"]["reading_flags"]
    assert set(flags["dropped_bare_display_readings"]) == {
        "display",
        "sewing machine display left value",
    }


def test_worker_unitless_counts_accepted_when_they_arrive():
    """Counts arriving from the station with no unit label
    (the sweep's quadrat table) are accepted and labelled
    as counts; the mean population is derived only."""
    readings = [
        {
            "label": f"Position ({x},{y}) Population",
            "value": value,
            "unit": "",
            "source": "seen",
        }
        for (x, y), value in [
            ((5, 15), 6), ((8, 11), 8), ((10, 2), 3),
            ((12, 10), 10), ((16, 15), 4), ((18, 7), 12),
            ((22, 13), 5), ((22, 17), 7), ((25, 7), 6),
            ((28, 5), 9),
        ]
    ] + [
        {
            "label": "Mean Population",
            "value": 7,
            "unit": "",
            "source": "seen",
        }
    ]
    result = build_generated_practical(_s73_analysis(readings))
    assert result.status == "ok", result.reasons
    counts = {
        r["name"]: r for r in result.recovered_readings
        if r["unit"] == "count"
    }
    assert len(counts) == 11
    assert counts["Position (18,7) Population"]["value"] == 12.0
    spec = result.template_data["observation_spec"]
    assert len(spec["rows"]) == 1
    assert 12.0 in spec["rows"][0].values()
    derived = {d["name"]: d for d in spec["derived_quantities"]}
    assert derived["Mean Population"]["value"] == 7.0
    assert derived["Mean Population"]["unit"] == "count"


def test_counts_with_units_still_work_as_before():
    """A count carrying its own unit label ("individuals")
    and an ordinary unit-stated reading are untouched."""
    analysis = _s73_analysis(
        readings=[
            {
                "label": "Position (5,15) Population",
                "value": 6,
                "unit": "individuals",
                "source": "seen",
            },
            {
                "label": "extension",
                "value": 3,
                "unit": "cm",
                "source": "seen",
            },
        ]
    )
    # The ordinary reading carries its evidence: a ruler
    # measuring a declared extension quantity (a unit-stated
    # value evidenced nowhere is dropped -- see
    # test_builder_evidence_gates).
    analysis["apparatus"].append({"name": "ruler", "quantity": 1})
    analysis["measured_quantities"].append(
        {"name": "extension", "unit": "cm"}
    )
    result = build_generated_practical(analysis)
    assert result.status == "ok", result.reasons
    by_name = {r["name"]: r for r in result.recovered_readings}
    assert by_name["Position (5,15) Population"]["unit"] == "individuals"
    assert by_name["extension"]["unit"] == "cm"
    assert by_name["extension"]["value"] == 3.0


def test_correction_accepts_unitless_count_but_not_display():
    """The review validator accepts a unitless count with
    count context (labelled "count") and still drops a
    bare display number."""
    from mimforge.muse_correction import validate_and_apply
    from test_muse_correction import _paint_draft, _worker_reply

    outcome = validate_and_apply(
        _worker_reply(
            _paint_draft(),
            [
                {
                    "kind": "add_reading",
                    "label": "count of daisies",
                    "value": 6,
                    "unit": "",
                    "source": "seen",
                },
                {
                    "kind": "add_reading",
                    "label": "display left value",
                    "value": 42,
                    "unit": "",
                    "source": "seen",
                },
            ],
        ),
        _paint_draft(),
        60.0,
        "we counted six daisies in the quadrat",
    )
    readings = outcome.corrected["readings"]
    assert readings == [
        {
            "label": "count of daisies",
            "value": 6.0,
            "unit": "count",
            "source": "seen",
        }
    ]
    assert len(outcome.dropped) == 1
    assert "no unit" in outcome.dropped[0]["reason"]


# ------------------------------------------------------- 2b library carry-over


def _new02_analysis():
    return {
        "practical_title": "Hooke's law",
        "readings": [
            {"label": "extension at 0.5 N", "value": 1.0, "unit": "cm", "source": "seen"},
            {"label": "extension at 1.0 N", "value": 3.0, "unit": "cm", "source": "seen"},
            {"label": "extension at 1.5 N", "value": 5.0, "unit": "cm", "source": "seen"},
            {"label": "extension at 2.0 N", "value": 7.0, "unit": "cm", "source": "seen"},
            {"label": "extension at 2.5 N", "value": 9.0, "unit": "cm", "source": "seen"},
        ],
    }


def _new04_analysis():
    return {
        "practical_title": "Titration",
        "readings": [
            {"label": "Initial Volume", "value": 6.88, "unit": "mL", "source": "seen"},
            {"label": "Volume of Analyte", "value": 10.0, "unit": "mL", "source": "seen"},
        ],
        "quantities": {
            "analyte volume": {"value": 10, "unit": "mL"},
            "initial volume": {"value": 6.88, "unit": "mL"},
        },
    }


def test_library_carryover_new02_readings_of_record():
    """new02's own extensions (0.5-2.5 N -> 1-9 cm) are
    carried into the Hooke library export as the readings
    of record; the template rows stay, labelled assumed."""
    data = apply_video_readings(
        load_template_data("hooke"), _new02_analysis()
    )
    block = data["video_readings"]
    assert block["video_contributed_measurement"] is True
    carried = {
        r["label"]: (r["value"], r["unit"]) for r in block["readings"]
    }
    assert carried == {
        "extension at 0.5 N": (1.0, "cm"),
        "extension at 1.0 N": (3.0, "cm"),
        "extension at 1.5 N": (5.0, "cm"),
        "extension at 2.0 N": (7.0, "cm"),
        "extension at 2.5 N": (9.0, "cm"),
    }
    spec = data["observation_spec"]
    assert "assumed values" in spec["rows_source"]
    assert spec["worked_result"]["video_verified"] is False
    assert "not video verification" in spec["worked_result"]["source"]
    # Template rows are unchanged -- relabelled, not replaced
    # by invented video rows.
    assert spec["rows"][0]["mass_g"] == 100

    example = build_worked_example(data)
    video = example["video_readings"]
    assert [row[1] for row in video["rows"]] == [
        "1 cm", "3 cm", "5 cm", "7 cm", "9 cm"
    ]
    assert "not verification of this video" in example["steps"][-1]


def test_library_carryover_new04_template_titres_not_video_verified():
    """new04's 6.88 ml initial volume is carried; the
    template titres (24.9/24.6) remain template assumptions
    and the template worked result is labelled template
    arithmetic, never video verification."""
    data = apply_video_readings(
        load_template_data("titration"), _new04_analysis()
    )
    block = data["video_readings"]
    carried = {
        r["label"]: (r["value"], r["unit"]) for r in block["readings"]
    }
    assert carried["Initial Volume"] == (6.88, "mL")
    assert carried["Volume of Analyte"] == (10.0, "mL")
    # The quantities restate the same readings: one each.
    assert len(block["readings"]) == 2
    spec = data["observation_spec"]
    assert [row["titre_cm3"] for row in spec["rows"]] == [
        24.9, 24.6, 24.6
    ]
    assert "assumed values" in spec["rows_source"]
    assert spec["worked_result"]["video_verified"] is False
    assert "not verification of this video" in block["note"]
    # No titre is invented from the video's initial volume.
    assert all(
        "titre" not in r["label"].lower() for r in block["readings"]
    )


def test_library_blueprint_renders_video_readings_first():
    """The exported worked-example section shows the video
    readings first, as the readings of record, and heads
    the template table as assumed values."""
    data = apply_video_readings(
        load_template_data("titration"), _new04_analysis()
    )
    html = _worked_example_html(data)
    video_at = html.index("READINGS RECOVERED FROM THIS VIDEO")
    template_at = html.index("TEMPLATE WORKED EXAMPLE")
    assert video_at < template_at
    assert "6.88 mL" in html
    assert "not verification of this video" in html
    assert "WORKED EXAMPLE — THE READINGS" not in html


def test_library_carryover_without_video_readings_labels_template():
    """With no readings recovered, the block says so plainly
    and the template values are still labelled assumed --
    never silently presented as the video's."""
    data = apply_video_readings(
        load_template_data("hooke"), {"readings": []}
    )
    block = data["video_readings"]
    assert block["readings"] == []
    assert block["video_contributed_measurement"] is False
    assert "No readings were recovered" in block["note"]
    assert data["observation_spec"]["worked_result"][
        "video_verified"
    ] is False
    example = build_worked_example(data)
    assert example["video_readings"]["rows"] == []


def test_video_readings_carryover_drops_bare_display_and_labels_counts():
    """The carry-over applies the same honesty rules: a bare
    display number is dropped, a unitless count is labelled
    as a count, and a mean is derived only."""
    analysis = {
        "readings": [
            {"label": "display", "value": 42, "unit": "", "source": "seen"},
            {
                "label": "Position (5,15) Population",
                "value": 6,
                "unit": "",
                "source": "seen",
            },
            {
                "label": "Mean Population",
                "value": 7,
                "unit": "",
                "source": "seen",
            },
        ]
    }
    carried = video_readings_from_analysis(analysis)
    by_label = {r["label"]: r for r in carried}
    assert "display" not in by_label
    assert by_label["Position (5,15) Population"]["unit"] == "count"
    assert by_label["Mean Population"].get("derived") is True

    data = apply_video_readings(load_template_data("hooke"), analysis)
    block = data["video_readings"]
    assert [r["label"] for r in block["readings"]] == [
        "Position (5,15) Population"
    ]
    assert [r["label"] for r in block["derived_readings"]] == [
        "Mean Population"
    ]


def test_apply_video_readings_never_mutates_the_template():
    template = load_template_data("hooke")
    before = copy.deepcopy(template)
    apply_video_readings(template, _new02_analysis())
    assert template == before
