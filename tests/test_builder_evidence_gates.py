"""Builder evidence gates (2026-12-12 follow-up wave).

Two analyse-side bleeds the correction validator alone cannot
stop, because the builder is the last gate for drafts whose
review never answered or never touched the entry:

* s62: the analyse station stated plain readings ("10 ft"
  shooting distances, "10 shots") evidenced nowhere -- no
  number stated, no instrument measuring them. They are
  dropped, named in the precision notes. Genuine instrument
  series (a spring-balance table) and stated numbers stay.
* s54: a camera tripod carried as candle-making apparatus.
  Filming gear is dropped at build time (recorded), unless
  the practical itself is filming; measurement cameras stay.
"""

from mimforge.generated_practical import build_generated_practical


def _analysis(**overrides):
    data = {
        "practical_title": "Shooting drill",
        "readability": {"readable": True, "reasons": []},
        "apparatus": [
            {"name": "basketball", "quantity": 1},
            {"name": "basketball hoop", "quantity": 1},
        ],
        "materials": [],
        "actions": [],
        "procedure_steps": [
            {
                "title": "Pick up and dribble",
                "detail": "Pick up the ball and dribble",
                "action": "grasp",
            },
            {
                "title": "Shoot",
                "detail": "Jump shot toward the basket",
                "action": "release",
            },
        ],
        "readings": [],
        "quantities": {},
        "hazards": [],
    }
    data.update(overrides)
    return data


def test_unsupported_plain_readings_dropped_and_named():
    data = _analysis(
        readings=[
            {"label": "shots instructed", "value": 10.0,
             "unit": "shots", "source": "seen"},
            {"label": "distance from basket low", "value": 10.0,
             "unit": "ft", "source": "seen"},
            {"label": "distance from basket high", "value": 15.0,
             "unit": "ft", "source": "seen"},
        ]
    )
    result = build_generated_practical(
        data,
        transcript_text="shot a few reps then switch sides",
        source_name="drill.mp4",
    )
    assert result.status == "ok"
    assert result.recovered_readings == ()
    notes = result.template_data["observation_spec"]["precision_notes"]
    assert "evidenced nowhere" in notes
    assert "distance from basket low = 10.0 ft" in notes


def test_instrument_series_readings_kept():
    data = _analysis(
        practical_title="Upthrust",
        apparatus=[
            {"name": "spring balance", "quantity": 1},
            {"name": "glass beaker", "quantity": 1},
        ],
        procedure_steps=[
            {
                "title": "Suspend the weight",
                "detail": "Hang the mass from the spring balance",
                "action": "hold",
            },
            {
                "title": "Lower into water",
                "detail": "Lower the mass into the beaker",
                "action": "release",
            },
        ],
        readings=[
            {"label": "W1 for 50 g", "value": 1.0, "unit": "N",
             "source": "seen"},
            {"label": "W2 for 50 g", "value": 0.87, "unit": "N",
             "source": "seen"},
            {"label": "W1 for 100 g", "value": 2.0, "unit": "N",
             "source": "seen"},
        ],
    )
    result = build_generated_practical(
        data, transcript_text="", source_name="upthrust.mp4"
    )
    assert result.status == "ok"
    values = {(r["name"], r["value"]) for r in result.recovered_readings}
    assert ("W1 for 50 g", 1.0) in values
    assert ("W2 for 50 g", 0.87) in values
    assert ("W1 for 100 g", 2.0) in values


def test_stated_number_reading_kept():
    data = _analysis(
        practical_title="Making tea",
        apparatus=[{"name": "kettle", "quantity": 1}],
        procedure_steps=[
            {
                "title": "Heat the water",
                "detail": "Heat the water to 100 degrees",
                "action": "hold",
            },
            {
                "title": "Pour",
                "detail": "Pour the water over the tea",
                "action": "pour",
            },
        ],
        readings=[
            {"label": "water temperature", "value": 100.0,
             "unit": "°C", "source": "seen"},
        ],
    )
    result = build_generated_practical(
        data, transcript_text="", source_name="tea.mp4"
    )
    assert result.status == "ok"
    assert any(
        r["value"] == 100.0 for r in result.recovered_readings
    )


def test_presented_size_series_kept():
    """r11 (random-20): legible fan-packaging size data the
    analysis transcribed -- a 52-inch fan size and a three-row
    room-size table -- was dropped because no physical
    instrument measured it. A step presenting size
    information plus a three-value same-unit series whose
    head word the steps name is a transcribed table."""
    data = _analysis(
        practical_title="Removing the old fan mounting bracket",
        apparatus=[
            {"name": "screwdriver", "quantity": 1},
            {"name": "ceiling fan mounting bracket", "quantity": 1},
        ],
        procedure_steps=[
            {
                "title": "Unscrew old mounting bracket",
                "detail": "Position screwdriver on bracket "
                "screws and rotate to loosen",
                "action": "rotate",
            },
            {
                "title": "Detach bracket from ceiling",
                "detail": "Pull loosened bracket down away from "
                "ceiling electrical box to expose wires",
                "action": "translate",
            },
            {
                "title": "Present replacement fan packaging",
                "detail": "Show new fan box and indicate size "
                "information",
                "action": "read",
            },
        ],
        readings=[
            {"label": "52 inch fan size", "value": 52.0,
             "unit": "inch", "source": "seen"},
            {"label": "400 sq ft room size", "value": 400.0,
             "unit": "sq ft", "source": "seen"},
            {"label": "225 sq ft room size", "value": 225.0,
             "unit": "sq ft", "source": "seen"},
            {"label": "100 sq ft room size", "value": 100.0,
             "unit": "sq ft", "source": "seen"},
        ],
    )
    result = build_generated_practical(
        data, transcript_text="", source_name="fan.mp4"
    )
    assert result.status == "ok"
    values = {(r["name"], r["value"]) for r in result.recovered_readings}
    assert ("52 inch fan size", 52.0) in values
    assert ("400 sq ft room size", 400.0) in values
    assert ("225 sq ft room size", 225.0) in values
    assert ("100 sq ft room size", 100.0) in values


def test_stitch_count_kept_when_counted_noun_in_steps():
    """r13 (random-20): review recovered the 74-stitch target
    and the builder dropped it because no step used a count
    verb. A count-labelled reading whose counted noun the
    steps name stands."""
    data = _analysis(
        practical_title="Crocheting",
        apparatus=[{"name": "crochet hook", "quantity": 1}],
        procedure_steps=[
            {
                "title": "Crochet stitches",
                "detail": "Manipulate yarn with crochet hook "
                "to pull loops through and extend crocheted "
                "chain",
                "action": "rotate",
            },
            {
                "title": "Continue crocheting",
                "detail": "Resume manipulating hook and yarn "
                "to add further stitches to strip",
                "action": "rotate",
            },
        ],
        readings=[
            {"label": "stitch count", "value": 74.0,
             "unit": "count", "source": "heard"},
        ],
    )
    result = build_generated_practical(
        data, transcript_text="", source_name="crochet.mp4"
    )
    assert result.status == "ok"
    assert any(
        r["value"] == 74.0 for r in result.recovered_readings
    )


def test_invented_count_of_unmentioned_things_dropped():
    data = _analysis(
        practical_title="Crocheting",
        apparatus=[{"name": "crochet hook", "quantity": 1}],
        procedure_steps=[
            {
                "title": "Crochet stitches",
                "detail": "Manipulate yarn with crochet hook "
                "to pull loops through",
                "action": "rotate",
            },
            {
                "title": "Continue crocheting",
                "detail": "Resume manipulating hook and yarn "
                "to add further stitches to strip",
                "action": "rotate",
            },
        ],
        readings=[
            {"label": "button count", "value": 12.0,
             "unit": "count", "source": "seen"},
        ],
    )
    result = build_generated_practical(
        data, transcript_text="", source_name="crochet.mp4"
    )
    assert result.status == "ok"
    assert result.recovered_readings == ()


def test_filming_gear_dropped_at_build_measurement_camera_kept():
    data = _analysis(
        practical_title="Making candles",
        apparatus=[
            {"name": "glass jars", "quantity": 1},
            {"name": "infrared thermometer", "quantity": 1},
            {"name": "camera tripod", "quantity": 1},
        ],
        procedure_steps=[
            {
                "title": "Melt the wax",
                "detail": "Melt the wax in the pitcher",
                "action": "hold",
            },
            {
                "title": "Pour the wax",
                "detail": "Pour the wax into the jars",
                "action": "pour",
            },
        ],
    )
    result = build_generated_practical(
        data, transcript_text="", source_name="candles.mp4"
    )
    assert result.status == "ok"
    names = [
        a["name"]
        for a in result.template_data["practical"]["apparatus"]
    ]
    assert "camera tripod" not in names
    assert "infrared thermometer" in names
    assert any("filming equipment" in w for w in result.warnings)


def test_filming_task_keeps_camera():
    data = _analysis(
        practical_title="Filming a short scene",
        apparatus=[
            {"name": "video camera", "quantity": 1},
            {"name": "camera tripod", "quantity": 1},
        ],
        procedure_steps=[
            {
                "title": "Set up the camera",
                "detail": "Mount the camera and frame the shot",
                "action": "hold",
            },
            {
                "title": "Film the scene",
                "detail": "Film the actors performing the scene",
                "action": "hold",
            },
        ],
    )
    result = build_generated_practical(
        data, transcript_text="", source_name="film.mp4"
    )
    assert result.status == "ok"
    names = [
        a["name"]
        for a in result.template_data["practical"]["apparatus"]
    ]
    assert "video camera" in names
    assert "camera tripod" in names
