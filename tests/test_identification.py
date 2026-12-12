"""Practical identification (Prince's order, 2026-12-07): the app
proposes the template a video shows -- or says plainly it cannot
tell -- and never forces a template's worked table onto the wrong
video.

Pins:
- (a) the Stage D clip (the helical-spring practical, recorded
  live through the Muse station) is VETOED to "cannot tell" by
  the measured-quantity rule: the video times oscillations
  (it counts 1 to 20, and the station's procedure times
  oscillations) and names no extension or load measurement,
  so no static-readings template is considered -- Hooke still
  tops the raw scores at 0.854 on apparatus alone, but the
  apparatus-sharing pair (Hooke's law vs spring oscillation)
  must not be decided by apparatus. The blueprint still
  states in plain words that the video contributed no
  measurement. Recorded fixture scores are HISTORICAL -- they
  were scored against the library as it then stood -- so a
  live re-score against today's seven-template library
  legitimately differs, and the tests say both numbers plainly
  instead of pretending they are the same;
- (a2) the Stage E density and optics clips, which could not be
  matched when no template for them existed, now propose
  density and optics at HIGH from their recorded Worker
  evidence;
- (b) a deliberately mismatched case (titration signals offered
  against the Hooke template, and pendulum evidence offered
  against the Hooke template) refuses / returns "cannot tell"
  rather than forcing Hooke; titration with its FULL apparatus
  now proposes titration at HIGH;
- (c) the unconfigured Worker path refuses honestly: nothing is
  sent, the local proposal stands, status "not_set_up".
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mimforge import blueprint, risk
from mimforge.bom import TIERS, PartsDB, generate_bom
from mimforge.delivery import (
    build_assessment,
    fingerprint_design,
    generate_checked_code,
)
from mimforge.design import GantryParameters, build_gantry
from mimforge.identification import (
    NO_MEASUREMENT_LINE,
    IdentificationEvidence,
    IdentificationProposal,
    _df,
    _load_profiles,
    _names_match,
    build_analyse_client,
    cause_effect_for_step,
    extract_cause_effect,
    identification_lines,
    identification_warnings,
    identify_video,
    motion_from_track,
    propose_template,
    refine_with_worker,
    score_templates,
)
from mimforge.muse_stations import (
    AnalysedApparatus,
    AnalyseVideoResult,
    VideoAnalysis,
)
from mimforge.narration import Transcript, TranscriptSegment
from mimforge.templates import load_template, load_template_data

FIXTURES = Path(__file__).parent / "fixtures"

# ------------------------------------------------------------ Stage D


def _stage_d_transcript() -> Transcript:
    data = json.loads(
        (FIXTURES / "stage_d_transcript.json").read_text(encoding="utf-8")
    )
    return Transcript(
        segments=[
            TranscriptSegment(s["start"], s["end"], s["text"])
            for s in data["segments"]
        ],
        language=data.get("language", ""),
        engine="faster-whisper",
    )


def _stage_d_recorded() -> dict:
    return json.loads(
        (FIXTURES / "stage_d_worker_analysis.json").read_text(
            encoding="utf-8"
        )
    )


def _stage_d_evidence() -> IdentificationEvidence:
    """The Stage D evidence, rebuilt from the recorded fixtures:
    the real transcript, the apparatus the station named live,
    the station's procedure summary, and the report's motion
    reading (no period was recovered -- static)."""
    recorded = _stage_d_recorded()["proposal"]
    transcript = _stage_d_transcript()
    return IdentificationEvidence(
        transcript_text=transcript.full_text,
        worker_apparatus=tuple(recorded["worker_apparatus"]),
        worker_sequence=recorded["worker_sequence"],
        motion="static",
    )


def test_stage_d_clip_is_vetoed_to_cannot_tell():
    recorded = _stage_d_recorded()["proposal"]
    # What the live station call said, recorded verbatim -- a
    # HISTORICAL score, against the three-template library of
    # the day: Hooke at 0.76 HIGH.
    assert recorded["worker_status"] == "ok"
    assert recorded["template_key"] == "hooke"
    assert recorded["confidence"] == 0.76
    assert recorded["band"] == "HIGH"
    assert recorded["status"] == "proposed"
    # Re-scoring the same recorded evidence against today's
    # seven-template library is "cannot tell" by the
    # measured-quantity veto (F1): the narration counts 1 to 20
    # and the station's procedure times oscillations, while no
    # extension or load measurement is named anywhere -- so no
    # static-readings template is considered, however strong
    # its apparatus score. Hooke still tops the raw scores at
    # 0.854 (apparatus 1.0, the spiral spring distinctive),
    # which is exactly why the veto exists: apparatus alone
    # must not decide Hooke's law against spring oscillation.
    # The best remaining template, the pendulum, scores 0.626,
    # below the 0.70 HIGH bar, so the video goes the generated
    # route instead of wearing the wrong template.
    proposal = propose_template(_stage_d_evidence())
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None
    assert proposal.confidence == 0.0
    assert proposal.worker_status == "not_asked"
    assert "times oscillations" in proposal.reason
    assert "no static-readings template was considered" in proposal.reason
    assert any(
        "times oscillations" in line for line in proposal.evidence_list
    )
    hooke = next(s for s in proposal.scores if s.key == "hooke")
    assert hooke.combined == pytest.approx(0.854)
    assert hooke.apparatus == 1.0
    assert "spiral spring" in hooke.matched_apparatus
    assert "slotted masses with hanger" in hooke.matched_apparatus
    assert list(hooke.distinctive_matched) == ["spiral spring"]
    pendulum = next(s for s in proposal.scores if s.key == "pendulum")
    assert pendulum.combined == pytest.approx(0.626)


def test_stage_d_veto_lifts_when_extension_is_named():
    """The same Stage D evidence WITH an extension measurement
    named is genuine Hooke evidence: the veto does not apply,
    and Hooke is proposed at HIGH. The veto is about the
    MEASURED quantity, not the apparatus -- name the extension
    and the spring video is Hooke's law again."""
    evidence = _stage_d_evidence()
    evidence = IdentificationEvidence(
        transcript_text=(
            evidence.transcript_text
            + " Measure the extension of the spring for each load."
        ),
        worker_apparatus=evidence.worker_apparatus,
        worker_sequence=(
            evidence.worker_sequence
            + " Measure the extension with the metre rule."
        ),
        motion=evidence.motion,
    )
    proposal = propose_template(evidence)
    assert proposal.status == "proposed"
    assert proposal.template_key == "hooke"
    assert proposal.band == "HIGH"
    assert proposal.confidence >= 0.70


STAGE_E = (
    Path.home()
    / "workspace"
    / "goals"
    / "hackathon-and-competition-planning"
    / "hidden_files"
    / "stage-e"
)


@pytest.mark.skipif(
    not (STAGE_E / "density" / "worker_id.json").is_file()
    or not (STAGE_E / "density" / "transcript.json").is_file(),
    reason="Stage E density evidence is not on this machine",
)
def test_density_worker_fixture_has_no_phantom_apparatus():
    """Wave 2 open question, as a regression: the density
    video's Worker refinement named 'pendulum bob' in the
    pendulum's matched apparatus, though the Worker's apparatus
    list contains no bob -- "pen" (the notebook pen) matched
    "pendulum bob" as a bare substring of "pendulum", and
    'spiral spring' was matched by the spring balance sharing
    the word "spring". Matched apparatus may only name things
    the evidence actually named: re-scoring the recorded Worker
    evidence, the pendulum's matched list is the retort stand
    alone and no spiral spring is matched anywhere -- the
    spring balance matches density, distinctively. The
    proposal is still honestly "cannot tell" on THIS evidence:
    its motion reading is the junk periodic one, so density
    tops the scores at 0.541, below the 0.70 HIGH bar, with a
    0.21 margin over the pendulum. (The corrected static re-run
    below proposes density.)"""
    worker = json.loads(
        (STAGE_E / "density" / "worker_id.json").read_text()
    )
    transcript = json.loads(
        (STAGE_E / "density" / "transcript.json").read_text()
    )
    recorded = worker["proposal"]
    evidence = IdentificationEvidence(
        transcript_text=transcript["full_text"],
        worker_apparatus=tuple(recorded["worker_apparatus"]),
        worker_sequence=recorded["worker_sequence"],
        motion="periodic",
        period_s=8.67,
    )
    proposal = propose_template(evidence)
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None
    for score in proposal.scores:
        assert "pendulum bob" not in score.matched_apparatus
        assert "spiral spring" not in score.matched_apparatus
    pendulum = next(s for s in proposal.scores if s.key == "pendulum")
    assert list(pendulum.matched_apparatus) == [
        "retort stand with clamp"
    ]
    assert pendulum.apparatus == pytest.approx(0.107)
    density = next(s for s in proposal.scores if s.key == "density")
    assert "spring balance" in density.distinctive_matched
    assert density.combined == pytest.approx(0.541)


#: The density video's recorded narration, verbatim -- the
#: ``full_text`` of ``stage-e/density/transcript.json`` (40
#: segments joined). Embedded so the regression test is
#: self-contained; the Worker fixture beside it is the copied
#: ``worker_id_rerun.json``.
DENSITY_RERUN_TRANSCRIPT = (
    "From our 20 gram, my weight in L is 0.20 nitsi I wonder if "
    "that's correct? I'll be able to know that it's correct Look "
    "at something Of course And that's the reason why I said The "
    "lab theory cannot congradulate the practicum If a majority "
    "of the students are working fine Then you should not argue "
    "What? I will be able to fight this already definitely "
    "Because our weight is energy It's balanced So, and our mass "
    "For this formula to work Our mass has to be what? In "
    "kilogram And if you look at this one on up 20 gram So I'm "
    "talking about it to kilogram We know that 1,000 gram is 1 "
    "kilo gram Is that correct So we're going to divide Since "
    "I'm not talking about it to 20 gram To kilogram or divided "
    "by 1000 So there are zero points Two The right one thought "
    "sorry 20 Was as The mass now 20 Divide 1,000 That's the "
    "limit is zero For zero two Which means my weight here The "
    "mass now You know how I'm not going to be 20 gram Now to "
    "kilogram"
)


def _density_rerun_evidence() -> IdentificationEvidence:
    """The density Worker re-run (2026-12-08 01:50), rebuilt from
    the recorded fixture: the real transcript, the apparatus the
    station named live, the station's procedure summary, and the
    corrected motion reading (static -- the junk period is gone)."""
    recorded = json.loads(
        (FIXTURES / "density_worker_rerun.json").read_text(
            encoding="utf-8"
        )
    )["proposal"]
    return IdentificationEvidence(
        transcript_text=DENSITY_RERUN_TRANSCRIPT,
        worker_apparatus=tuple(recorded["worker_apparatus"]),
        worker_sequence=recorded["worker_sequence"],
        motion="static",
    )


def test_density_rerun_proposes_density():
    """The density Worker re-run, then and now. HISTORICAL: it
    proposed HOOKE at 0.545 MEDIUM for a WAEC 2024 upthrust /
    relative density video that then had no library template --
    the proposal rested on apparatus shared by several
    practicals (a retort stand and slotted masses) plus a
    generic transcript and static motion, and the distinctive-
    grounding rule rightly turned that into "cannot tell".
    NOW the library carries the density template, so the same
    recorded evidence proposes DENSITY at 0.739 HIGH: the spring
    balance the station named is density's alone, and the
    consumables (water, liquid L) and the marker disc do not
    dilute its apparatus score. The beaker the station named is
    matched but NOT distinctive -- the electrolysis cell is a
    beaker too, so the beaker no longer names density alone
    (it did before electrolysis joined the library). Hooke still
    scores on the shared stand and masses, but with nothing
    distinctive matched it cannot be proposed."""
    recorded = json.loads(
        (FIXTURES / "density_worker_rerun.json").read_text(
            encoding="utf-8"
        )
    )["proposal"]
    assert recorded["status"] == "proposed"
    assert recorded["template_key"] == "hooke"
    assert recorded["confidence"] == 0.545
    assert recorded["band"] == "MEDIUM"
    proposal = propose_template(_density_rerun_evidence())
    assert proposal.status == "proposed"
    assert proposal.template_key == "density"
    assert proposal.template_id == "waec-physics-density-upthrust"
    assert proposal.confidence == pytest.approx(0.739)
    assert proposal.band == "HIGH"
    density = next(s for s in proposal.scores if s.key == "density")
    assert density.apparatus == pytest.approx(0.655)
    assert "spring balance" in density.distinctive_matched
    assert "beaker" in density.matched_apparatus
    assert "beaker" not in density.distinctive_matched
    assert "water" not in density.matched_apparatus
    assert "liquid L" not in density.matched_apparatus
    assert "marker disc" not in density.matched_apparatus
    hooke = next(s for s in proposal.scores if s.key == "hooke")
    assert hooke.combined == pytest.approx(0.539)
    assert hooke.distinctive_matched == ()
    margin = proposal.confidence - hooke.combined
    assert margin >= 0.08


#: The optics video's recorded narration, verbatim -- the
#: ``full_text`` of ``stage-e/optics/transcript.json`` -- and
#: the apparatus / procedure summary the station named live.
#: Embedded so the regression is self-contained.
OPTICS_TRANSCRIPT = (
    "athasai cd of decreasing so that p3 we cover the two images "
    "of p1 and p2 I used p4 it taught 4p you cover the images of "
    "p3 so after that you remove the 4p and the and it is in join "
    "p3 and p4 cd use your right hand to look at"
)
OPTICS_WORKER_APPARATUS = (
    "glass block",
    "optical pins",
    "white paper",
    "ruler",
    "protractor",
    "pencil",
)
OPTICS_WORKER_SEQUENCE = (
    "place glass block on paper and align pins around it for "
    "sighting, adjust pins and observe alignment, remove block "
    "and pins, then use protractor and ruler with pencil to "
    "draw and measure lines on paper"
)


def test_optics_recorded_evidence_proposes_optics():
    """The Stage E optics clip, then and now. HISTORICAL: the
    station named the glass block, optical pins, white paper,
    ruler, protractor and pencil exactly, but no optics
    template existed, so the honest answer was "cannot tell"
    (best match Hooke at 0.158). NOW the library carries the
    optics template and the same recorded evidence proposes
    OPTICS at 0.92 HIGH, apparatus 1.0 on the durable items
    alone -- the consumable white paper and pencil the station
    also named are not identification apparatus and are not
    matched, though they remain in the practical. The ruler the
    station named is matched but NOT distinctive: a ruler is a
    metre rule, and the metre rule is carried by four
    templates now -- so the distinctive items are the glass
    block, the optical pins and the protractor alone."""
    proposal = propose_template(
        IdentificationEvidence(
            transcript_text=OPTICS_TRANSCRIPT,
            worker_apparatus=OPTICS_WORKER_APPARATUS,
            worker_sequence=OPTICS_WORKER_SEQUENCE,
            motion="static",
        )
    )
    assert proposal.status == "proposed"
    assert proposal.template_key == "optics"
    assert proposal.template_id == "waec-physics-optics-glass-block"
    assert proposal.confidence == pytest.approx(0.92)
    assert proposal.band == "HIGH"
    optics = next(s for s in proposal.scores if s.key == "optics")
    assert optics.apparatus == 1.0
    assert list(optics.matched_apparatus) == [
        "glass block",
        "optical pins",
        "ruler",
        "protractor",
    ]
    assert list(optics.distinctive_matched) == [
        "glass block",
        "optical pins",
        "protractor",
    ]
    assert "white paper" not in optics.matched_apparatus
    assert "pencil" not in optics.matched_apparatus
    margin = proposal.confidence - max(
        s.combined for s in proposal.scores if s.key != "optics"
    )
    assert margin >= 0.08


def test_names_match_needs_whole_words():
    """A matched apparatus name must be a name the evidence
    actually used: one name contains the other as a run of
    whole stemmed words, or the evidence names more than half
    of the item's own words. A bare substring is not a naming
    ("pen" hides inside "pendulum"), and one shared generic
    word is not a naming either ("spring balance" shares only
    "spring" with "spiral spring"; "slotted mass" shares only
    "mass" with "known mass"). A spring balance is not a spiral
    spring, either way round; a slotted mass IS the slotted
    masses with hanger, and thread IS the thread loops."""
    assert not _names_match("pendulum bob", "pen")
    assert not _names_match("spiral spring", "spring balance")
    assert not _names_match("spring balance", "spiral spring")
    assert not _names_match("known mass", "slotted mass")
    assert not _names_match("unknown mass", "slotted mass")
    assert not _names_match("thread loops", "inextensible thread")
    assert _names_match("retort stand with clamp", "retort stand")
    assert _names_match("retort stand", "retort stand with clamp")
    assert _names_match(
        "slotted masses with hanger", "slotted mass"
    )
    assert _names_match(
        "slotted mass", "slotted masses with hanger"
    )
    assert _names_match("thread", "thread loops")
    assert _names_match("thread loops", "thread")
    assert _names_match("thread", "inextensible thread")
    assert _names_match("spiral spring", "spiral spring")
    assert _names_match("metre rule", "metre rule")


def test_df_counts_same_apparatus_not_shared_tokens():
    """Document frequency is by same apparatus, recognised by
    _same_apparatus -- never by a shared token. The spring balance
    does not steal the spiral spring's distinctiveness (each
    is carried by one template alone), while genuinely shared
    apparatus keeps df above 1: slotted mass == slotted masses
    with hanger (density + Hooke), thread == thread loops
    (density + pendulum + moments), and the retort stand and
    metre rule are each carried by four templates (the titration
    template carries the stand; the optics template's ruler is
    a metre rule by alias). A bare balance is NOT a spring
    balance -- the electrolysis template's "balance" does not
    steal the density template's "spring balance"
    distinctiveness -- while the electrolysis cell IS a beaker,
    so the beaker is shared by density and electrolysis."""
    profiles = _load_profiles()
    assert {p.key for p in profiles} == {
        "density",
        "electrolysis",
        "hooke",
        "moments",
        "optics",
        "pendulum",
        "titration",
    }
    assert _df("spring balance", profiles) == 1
    assert _df("balance", profiles) == 1
    assert _df("spiral spring", profiles) == 1
    assert _df("slotted mass", profiles) == 2
    assert _df("slotted masses with hanger", profiles) == 2
    assert _df("thread", profiles) == 3
    assert _df("thread loops", profiles) == 3
    assert _df("retort stand with clamp", profiles) == 4
    assert _df("metre rule", profiles) == 4
    assert _df("ruler", profiles) == 4
    assert _df("known mass", profiles) == 1
    assert _df("glass block", profiles) == 1
    assert _df("beaker", profiles) == 2
    assert _df("white paper", profiles) == 0
    assert _df("solid S", profiles) == 1


def test_df_zero_for_apparatus_no_template_carries():
    """An item no template carries has document frequency 0 --
    never a phantom 1. A tokenless name (nothing but stopwords)
    is carried by no template either."""
    profiles = _load_profiles()
    assert _df("oscilloscope", profiles) == 0
    assert _df("the", profiles) == 0
    assert _df("", profiles) == 0


def test_names_match_aliases():
    """Apparatus vocabulary aliases: the Worker naming a thing
    by its bench name still matches the template's name for it.
    Drawing pins are optical pins, a ruler is a metre rule, a
    helical spring is a spiral spring, string is thread, and a
    bob is a pendulum bob -- each alias applies whole-word and
    only when the canonical name is not already there, so
    "pendulum bob" never becomes "pendulum pendulum bob". The
    aliases deliberately do NOT cover "scale" (a weighing scale
    is not a measuring rule) or stopwatch / stop clock (the
    same instrument, but aliasing would merge their document
    frequencies)."""
    assert _names_match("optical pins", "drawing pins")
    assert _names_match("drawing pins", "optical pins")
    assert _names_match("metre rule", "ruler")
    assert _names_match("metre rule", "metre ruler")
    assert _names_match("metre rule", "meter rule")
    assert _names_match("spiral spring", "helical spring")
    assert _names_match("thread", "string")
    assert _names_match("pendulum bob", "bob")
    assert _names_match("pendulum bob", "pendulum bob")
    assert not _names_match("metre rule", "scale")
    assert not _names_match("stopwatch", "stop clock")


def test_identification_apparatus_is_durable_only():
    """Identification apparatus is durable apparatus only:
    consumables (density's water and liquid L, optics' white
    paper and pencil) and marker-disc filming aids (density,
    Hooke, moments) are excluded from every template's
    identification profile, consistently -- while the full
    template apparatus, which BOM and scene read, still
    carries them, consumable flags and all."""
    profiles = {p.key: p for p in _load_profiles()}
    assert list(profiles["density"].apparatus) == [
        "retort stand with clamp",
        "spring balance",
        "slotted mass",
        "solid S",
        "beaker",
        "thread",
    ]
    assert list(profiles["optics"].apparatus) == [
        "glass block",
        "optical pins",
        "ruler",
        "protractor",
    ]
    for profile in profiles.values():
        assert "marker disc" not in profile.apparatus
    # The practicals themselves are unchanged: consumables and
    # the marker disc remain in the template data.
    density = load_template_data("density")["practical"]["apparatus"]
    by_name = {item["name"]: item for item in density}
    assert by_name["water"]["consumable"] is True
    assert by_name["liquid L"]["consumable"] is True
    assert "marker disc" in by_name
    optics = load_template_data("optics")["practical"]["apparatus"]
    by_name = {item["name"]: item for item in optics}
    assert by_name["white paper"]["consumable"] is True
    assert by_name["pencil"]["consumable"] is True
    # Naming only consumables and a filming aid evidences no
    # template's apparatus at all.
    evidence = IdentificationEvidence(
        worker_apparatus=(
            "water",
            "liquid L",
            "white paper",
            "pencil",
            "marker disc",
        ),
        motion="static",
    )
    for score in score_templates(evidence):
        assert score.apparatus == 0.0
        assert score.matched_apparatus == ()
    assert propose_template(evidence).status == "cannot_tell"


def test_stage_d_local_only_cannot_tell():
    """Without the Worker, the Stage D evidence cannot identify
    the practical: the narration names no apparatus and counts
    without naming what it times. "Cannot tell" is the honest
    outcome -- the local path refuses rather than guessing."""
    transcript = _stage_d_transcript()
    proposal = propose_template(
        IdentificationEvidence.from_transcript(transcript),
        motion="static",
    )
    # motion_from_track agrees, with its guard: a track with no
    # period is "static" ONLY with positive static evidence
    # (the track passed identity); without it, it is "none" --
    # never a gift of static motion to every static template.
    assert motion_from_track(track=object(), periodic=None) == "none"
    assert (
        motion_from_track(
            track=object(), periodic=None, static_evidence=True
        )
        == "static"
    )
    assert motion_from_track(track=None, periodic=None) == "none"
    assert motion_from_track(track=None, periodic={"mean_period_s": 1.9}) == (
        "periodic"
    )
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None
    assert proposal.confidence == 0.0
    assert "apparatus" in proposal.reason


def test_stage_d_blueprint_states_no_measurement():
    """The blueprint for the identified Hooke practical names the
    identification and its confidence -- and still states in
    plain words that the video contributed no measurement, so the
    worked values are never read as measurements from the video."""
    recorded = IdentificationProposal.from_dict(
        _stage_d_recorded()["proposal"]
    )
    doc = _build_blueprint(
        template_data=load_template_data("hooke"),
        identification=recorded.to_dict(),
    )
    assert "IDENTIFICATION" in doc
    assert "Hooke" in doc
    # The recorded confidence, in plain sight.
    assert f"{recorded.confidence:.2f}" in doc
    assert "HIGH CONFIDENCE" in doc
    # The no-measurement line, in plain words (the apostrophe is
    # HTML-escaped in the document, so the two halves are checked
    # separately).
    assert "The video contributed no measurement to this blueprint" in doc
    assert "not measurements from the video" in doc
    # The worked example is still there -- as a worked example,
    # with the no-measurement line beside it, not as a
    # measurement.
    assert "WORKED EXAMPLE" in doc or "worked example" in doc.lower()
    # And the QNX section is untouched by the identification.
    assert "QNX" in doc


def test_blueprint_without_identification_is_unchanged():
    doc = _build_blueprint(template_data=load_template_data("hooke"))
    assert "IDENTIFICATION" not in doc
    assert "The video contributed no measurement" not in doc


def test_blueprint_identification_with_measurements_says_so():
    """When the caller knows the video supplied measured rows,
    the no-measurement line is NOT rendered."""
    recorded = IdentificationProposal.from_dict(
        _stage_d_recorded()["proposal"]
    )
    recorded.video_contributed_measurement = True
    doc = _build_blueprint(
        template_data=load_template_data("hooke"),
        identification=recorded.to_dict(),
    )
    assert "IDENTIFICATION" in doc
    assert "The video contributed no measurement" not in doc


def test_blueprint_cannot_tell_renders_plainly():
    proposal = IdentificationProposal(
        status="cannot_tell",
        reason="The video could not be matched to a practical.",
    )
    doc = _build_blueprint(
        template_data=load_template_data("hooke"),
        identification=proposal.to_dict(),
    )
    assert "could not be matched" in doc
    assert "The video contributed no measurement to this blueprint" in doc
    assert "not measurements from the video" in doc


def test_identification_html_never_breaks_the_export():
    from mimforge.blueprint import _identification_html

    assert _identification_html(None) == ""
    # An empty record is a well-formed "cannot tell": it renders
    # the plain cannot-tell block, never a crash.
    assert "could not be matched" in _identification_html({})
    # Truly malformed records render nothing.
    assert _identification_html({"template_key": 123}) == ""
    assert _identification_html("hooke") == ""
    assert _identification_html({"confidence": "high"}) == ""
    assert _identification_html({"confidence": 1.5}) == ""


# ------------------------------------------------------------ mismatch


TITRATION_TRANSCRIPT = (
    "Add sodium hydroxide from the burette into the conical flask. "
    "Swirl the flask and watch for the endpoint, when the pink "
    "colour disappears. Record the titre: 24.60 cubic centimetres. "
    "Repeat the titration until the titres agree."
)
TITRATION_APPARATUS = ("burette", "conical flask", "pipette")


def _titration_evidence() -> IdentificationEvidence:
    return IdentificationEvidence(
        transcript_text=TITRATION_TRANSCRIPT,
        worker_apparatus=TITRATION_APPARATUS,
        worker_sequence=(
            "The tutor runs sodium hydroxide from a burette into a "
            "flask until the indicator changes colour."
        ),
        motion="static",
    )


def test_titration_signals_against_hooke_refuse():
    """Titration signals offered against the Hooke template: the
    answer is "cannot tell", naming Hooke as unsupported -- never
    a forced Hooke proposal."""
    proposal = propose_template(_titration_evidence(), candidate="hooke")
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None
    assert proposal.template_key != "hooke"
    assert "Hooke" in proposal.reason
    assert "not" in proposal.reason


def test_titration_signals_without_candidate_cannot_tell():
    """Titration signals with only burette, pipette and flask
    named: the answer is still "cannot tell" -- titration tops
    the scores at 0.653 with all three distinctive, but its
    apparatus score is only 0.545 (three of six durable items)
    and static motion scores only 0.4 for a calculation
    practical, so 0.653 is the most this evidence can reach
    and it stays below the 0.70 HIGH bar. Name the rest of the
    bench (white tile, retort stand, wash bottle) and it
    proposes -- see the next test."""
    proposal = propose_template(_titration_evidence())
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None
    titration = next(s for s in proposal.scores if s.key == "titration")
    assert titration.combined == pytest.approx(0.653)
    assert titration.apparatus == pytest.approx(0.545)
    assert list(titration.distinctive_matched) == [
        "burette",
        "pipette",
        "conical flask",
    ]


def test_titration_full_apparatus_proposes():
    """Titration with its FULL durable apparatus named -- burette,
    pipette, conical flask, white tile, retort stand, wash
    bottle -- proposes titration at 0.88 HIGH: apparatus 1.0 on
    the durable items, transcript 1.0, and five distinctive
    items (the retort stand is shared, so it grounds nothing).
    A real titration video shows the tile under the flask, the
    stand holding the burette and the wash bottle -- naming
    them is the full bench, not invented evidence."""
    evidence = IdentificationEvidence(
        transcript_text=TITRATION_TRANSCRIPT,
        worker_apparatus=(
            "burette",
            "conical flask",
            "pipette",
            "white tile",
            "retort stand with clamp",
            "wash bottle",
        ),
        worker_sequence=(
            "The tutor runs sodium hydroxide from a burette into a "
            "flask until the indicator changes colour."
        ),
        motion="static",
    )
    proposal = propose_template(evidence)
    assert proposal.status == "proposed"
    assert proposal.template_key == "titration"
    assert proposal.template_id == "waec-chemistry-titration-acid-base"
    assert proposal.confidence == pytest.approx(0.88)
    assert proposal.band == "HIGH"
    titration = next(s for s in proposal.scores if s.key == "titration")
    assert titration.apparatus == 1.0
    assert list(titration.distinctive_matched) == [
        "burette",
        "pipette",
        "conical flask",
        "white tile",
        "wash bottle",
    ]
    margin = proposal.confidence - max(
        s.combined for s in proposal.scores if s.key != "titration"
    )
    assert margin >= 0.08


def test_pendulum_evidence_against_hooke_refuses():
    """A real registered template against the wrong candidate:
    pendulum evidence (bob, thread, stopwatch, a genuine period)
    offered against Hooke refuses instead of forcing Hooke."""
    evidence = IdentificationEvidence(
        transcript_text=(
            "Time twenty oscillations of the pendulum bob. "
            "Release the bob and start the stopwatch as it passes "
            "the centre. Count twenty swings."
        ),
        worker_apparatus=(
            "pendulum bob",
            "thread",
            "retort stand",
            "stopwatch",
        ),
        worker_sequence=(
            "The bob swings from a thread and the tutor times "
            "twenty oscillations with a stopwatch."
        ),
        motion="periodic",
        period_s=1.9,
    )
    # Without a candidate the same evidence proposes the
    # pendulum, at 0.839 HIGH in the seven-template library.
    free = propose_template(evidence)
    assert free.status == "proposed"
    assert free.template_key == "pendulum"
    assert free.confidence == pytest.approx(0.839)
    assert free.band == "HIGH"
    # Against Hooke it refuses.
    against = propose_template(evidence, candidate="hooke")
    assert against.status == "cannot_tell"
    assert against.template_key is None
    assert "pendulum" in against.reason.lower() or "Pendulum" in against.reason


#: Genuine Hooke evidence: the extension IS named, so the
#: measured-quantity veto does not apply and Hooke proposes.
GENUINE_HOOKE_EVIDENCE = IdentificationEvidence(
    transcript_text=(
        "Add a hundred gram mass and measure the extension of "
        "the spring with the metre rule. Record the load and "
        "the extension for each mass."
    ),
    worker_apparatus=(
        "retort stand with clamp",
        "spiral spring",
        "slotted masses with hanger",
        "metre rule",
    ),
    worker_sequence=(
        "Hang masses from the spring and measure the extension "
        "of the spring for each load."
    ),
    motion="static",
)


def test_candidate_agreement_is_kept():
    """A candidate the evidence DOES support is proposed, with
    the agreement noted -- the candidate path is not a blanket
    refusal. (Stage D evidence no longer supports Hooke as a
    candidate: it is vetoed for naming no extension. Genuine
    Hooke evidence, which names the extension, is the case
    that must still agree.)"""
    proposal = propose_template(GENUINE_HOOKE_EVIDENCE, candidate="hooke")
    assert proposal.status == "proposed"
    assert proposal.template_key == "hooke"
    assert any(
        "agrees with the teacher" in line
        for line in proposal.evidence_list
    )


def test_stage_d_candidate_hooke_is_vetoed():
    """Stage D evidence against the Hooke candidate: the veto
    removes Hooke from consideration, so the candidate is not
    supported -- "cannot tell", naming the veto, never a forced
    Hooke proposal."""
    proposal = propose_template(_stage_d_evidence(), candidate="hooke")
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None
    assert "times oscillations" in proposal.reason
    assert "Hooke" in proposal.reason


def test_unknown_candidate_cannot_tell():
    proposal = propose_template(
        _stage_d_evidence(), candidate="potentiometer"
    )
    assert proposal.status == "cannot_tell"
    assert "not a registered" in proposal.reason


# ------------------------------------------------------- unconfigured


def test_unconfigured_worker_refuses_honestly(monkeypatch):
    """No Worker configured: nothing is sent, the local proposal
    stands, status "not_set_up"."""
    monkeypatch.setenv("MIMFORGE_WORKER_URL", "")  # explicit disable
    assert build_analyse_client() is None
    local = propose_template(_stage_d_evidence())
    refined = refine_with_worker(_stage_d_evidence())
    assert refined.worker_status == "not_set_up"
    assert refined.template_key == local.template_key
    assert refined.confidence == local.confidence
    assert any("not set up" in line for line in refined.evidence_list)


def test_unavailable_worker_keeps_the_local_proposal():
    """The Worker answers unusably: the local proposal stands,
    with the status recorded -- never a fabricated refinement."""

    class _DeadClient:
        def analyse(self, frames, duration_s, hints=None):
            return AnalyseVideoResult(status="unavailable")

    local = propose_template(_stage_d_evidence())
    refined = refine_with_worker(
        _stage_d_evidence(),
        sampled_frames=[{"t": 0.0, "jpeg_b64": "AAAA"}],
        duration_s=70.0,
        analyse_client=_DeadClient(),
    )
    assert refined.worker_status == "unavailable"
    assert refined.template_key == local.template_key
    assert refined.confidence == local.confidence


def test_worker_refinement_merges_apparatus():
    """A usable Worker reply refines the local proposal: the
    Stage D local "cannot tell" becomes Hooke once the station
    names the spring and the masses."""

    class _LiveClient:
        def analyse(self, frames, duration_s, hints=None):
            return AnalyseVideoResult(
                status="ok",
                analysis=VideoAnalysis(
                    apparatus=(
                        AnalysedApparatus(name="retort stand"),
                        AnalysedApparatus(name="spiral spring"),
                        AnalysedApparatus(name="metre rule"),
                        AnalysedApparatus(name="slotted mass"),
                        AnalysedApparatus(name="stopwatch"),
                    ),
                    sequence=(
                        "Attach masses to a vertical spring, "
                        "measure the extension with a metre rule."
                    ),
                ),
            )

    transcript = _stage_d_transcript()
    local = propose_template(
        IdentificationEvidence.from_transcript(transcript),
        motion="static",
    )
    assert local.status == "cannot_tell"
    refined = refine_with_worker(
        IdentificationEvidence(
            transcript_text=transcript.full_text, motion="static"
        ),
        sampled_frames=[{"t": 0.0, "jpeg_b64": "AAAA"}],
        duration_s=70.0,
        analyse_client=_LiveClient(),
    )
    assert refined.worker_status == "ok"
    assert refined.status == "proposed"
    assert refined.template_key == "hooke"
    assert refined.worker_apparatus == (
        "retort stand",
        "spiral spring",
        "metre rule",
        "slotted mass",
        "stopwatch",
    )


def test_identify_video_unreadable_never_raises():
    proposal = identify_video("/no/such/video.mp4")
    assert proposal.status == "cannot_tell"
    assert "could not be read" in proposal.reason


def test_identify_video_unconfigured_sends_nothing(monkeypatch):
    """No Worker configured and no client passed: identify_video
    answers locally without sampling frames off the computer."""
    monkeypatch.setenv("MIMFORGE_WORKER_URL", "")  # explicit disable
    proposal = identify_video(
        "/no/such/video.mp4",
        transcript=_stage_d_transcript(),
        motion="static",
    )
    assert proposal.status == "cannot_tell"
    assert proposal.worker_status == "not_set_up"


# ------------------------------------------------------------ scoring


def test_apparatus_idf_a_shared_rule_is_not_distinctive():
    """A metre rule alone is carried by four of the seven
    templates (Hooke, moments, optics via its ruler, pendulum):
    it scores a little apparatus for each carrier and nothing
    for density, titration or electrolysis, but it is
    distinctive of none of them, so it can never ground a
    proposal -- "cannot tell"."""
    evidence = IdentificationEvidence(
        worker_apparatus=("metre rule",), motion="none"
    )
    scores = {s.key: s for s in score_templates(evidence)}
    for key in ("hooke", "moments", "pendulum"):
        assert scores[key].apparatus > 0.0
        assert list(scores[key].matched_apparatus) == ["metre rule"]
    assert scores["optics"].apparatus > 0.0
    assert list(scores["optics"].matched_apparatus) == ["ruler"]
    for key in ("density", "titration", "electrolysis"):
        assert scores[key].apparatus == 0.0
    for score in scores.values():
        assert score.distinctive_matched == ()
    assert propose_template(evidence).status == "cannot_tell"


def test_shared_apparatus_alone_cannot_identify():
    """Apparatus shared by several practicals cannot identify
    one: a retort stand and slotted masses, a Hooke-sounding
    narration and static motion score Hooke 0.648 combined with
    apparatus 0.545 and a wide lead -- but nothing in the video
    names the apparatus only Hooke uses, and 0.648 is below the
    0.70 HIGH bar, so the answer is "cannot tell"."""
    evidence = IdentificationEvidence(
        transcript_text=(
            "Add slotted masses to the load and read the extension "
            "against the metre rule. Plot extension against load "
            "to find the constant of the setup."
        ),
        worker_apparatus=("retort stand", "slotted masses"),
        motion="static",
    )
    proposal = propose_template(evidence)
    hooke = next(s for s in proposal.scores if s.key == "hooke")
    # The apparatus and margin bars clear; the HIGH confidence
    # bar and the distinctive-grounding rule do not.
    assert hooke.combined == pytest.approx(0.699)
    assert hooke.apparatus == pytest.approx(0.559)
    assert hooke.combined - max(
        s.combined for s in proposal.scores if s.key != "hooke"
    ) >= 0.08
    assert hooke.distinctive_matched == ()
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None
    assert "retort stand" in proposal.reason
    assert "slotted masses" in proposal.reason


def test_distinctive_item_grounds_a_high_proposal():
    """The spiral spring is Hooke's alone: with it seen, a
    strong Hooke narration and static motion, the proposal is
    Hooke at HIGH -- and the score records the spring as the
    distinctive item that grounds it."""
    evidence = IdentificationEvidence(
        transcript_text=(
            "Hang the spiral spring from the retort stand and add "
            "slotted masses one at a time. Read the extension of "
            "the spring against the metre rule for each load, then "
            "plot extension against load to find the spring "
            "constant."
        ),
        worker_apparatus=(
            "retort stand",
            "spiral spring",
            "slotted mass",
        ),
        motion="static",
    )
    proposal = propose_template(evidence)
    assert proposal.status == "proposed"
    assert proposal.template_key == "hooke"
    assert proposal.confidence >= 0.70
    assert proposal.band == "HIGH"
    hooke = next(s for s in proposal.scores if s.key == "hooke")
    assert list(hooke.distinctive_matched) == ["spiral spring"]


def test_motion_periodic_favours_the_pendulum():
    evidence = IdentificationEvidence(motion="periodic", period_s=1.9)
    scores = {s.key: s for s in score_templates(evidence)}
    assert scores["pendulum"].motion == 1.0
    assert scores["hooke"].motion == 0.0
    assert scores["moments"].motion == 0.0


def test_motion_static_favours_static_templates():
    evidence = IdentificationEvidence(motion="static")
    scores = {s.key: s for s in score_templates(evidence)}
    assert scores["hooke"].motion == 0.6
    assert scores["moments"].motion == 0.6
    assert scores["density"].motion == 0.6
    assert scores["optics"].motion == 0.6
    assert scores["pendulum"].motion == 0.2


def test_no_motion_is_no_evidence():
    evidence = IdentificationEvidence(motion="none")
    for score in score_templates(evidence):
        assert score.motion == 0.0


def test_close_call_is_cannot_tell():
    """Two templates within the margin: no proposal, however
    high the top score -- a coin toss is not an identification."""
    evidence = IdentificationEvidence(
        worker_apparatus=("metre rule", "marker disc"),
        motion="static",
    )
    scores = score_templates(evidence)
    top, second = scores[0], scores[1]
    assert top.combined - second.combined < 0.08
    assert propose_template(evidence).status == "cannot_tell"


def test_low_confidence_is_labelled_as_such():
    """Thin evidence -- one distinctive item seen, one short
    sentence, static motion -- scores Hooke 0.641, below the
    0.70 HIGH bar, so it is "cannot tell" rather than a LOW proposal:
    no live proposal sits below HIGH. The LOW labelling itself
    is pinned on a hand-built LOW proposal record below, so the
    plain words for old recorded LOW proposals stay tested
    without depending on a live LOW proposal."""
    evidence = IdentificationEvidence(
        transcript_text=(
            "Hang the spring and read the extension against the "
            "metre rule."
        ),
        worker_apparatus=("spiral spring",),
        motion="static",
    )
    proposal = propose_template(evidence)
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None
    assert "0.70" in proposal.reason
    # A hand-built LOW proposal still renders as LOW CONFIDENCE
    # in the draft warnings and the blueprint lines.
    low = IdentificationProposal(
        template_key="hooke",
        template_id="waec-physics-hooke-law",
        title="Hooke's law: determination of the spring constant "
        "from extension and load",
        confidence=0.47,
        band="LOW",
        status="proposed",
        reason=(
            "Hooke's law: determination of the spring constant "
            "from extension and load leads the next match by 0.24 "
            "at confidence 0.47."
        ),
    )
    warnings = identification_warnings(low)
    assert any("LOW CONFIDENCE" in line for line in warnings)
    lines = identification_lines(low)
    assert any("Low confidence" in line for line in lines)
    assert NO_MEASUREMENT_LINE in lines


def test_spoken_apparatus_counts_half():
    """Apparatus the narration names is evidence, but weaker
    than vision: the same spring spoken scores below the same
    spring seen."""
    spoken = IdentificationEvidence(
        transcript_text="Clamp the spiral spring so it hangs vertically.",
        motion="static",
    )
    seen = IdentificationEvidence(
        worker_apparatus=("spiral spring",), motion="static"
    )
    spoken_score = next(
        s for s in score_templates(spoken) if s.key == "hooke"
    )
    seen_score = next(
        s for s in score_templates(seen) if s.key == "hooke"
    )
    assert spoken_score.apparatus > 0.0
    assert seen_score.apparatus > spoken_score.apparatus
    assert "spiral spring" in spoken_score.transcript_matched_apparatus


def test_proposal_round_trip():
    recorded = IdentificationProposal.from_dict(
        _stage_d_recorded()["proposal"]
    )
    again = IdentificationProposal.from_dict(recorded.to_dict())
    assert again.to_dict() == recorded.to_dict()
    assert again.plain().startswith("IDENTIFICATION")
    # The distinctive-grounding field round-trips too: a fresh
    # re-score records the spiral spring as Hooke's distinctive
    # item, and it survives the dict round trip.
    fresh = propose_template(_stage_d_evidence())
    hooke = next(s for s in fresh.scores if s.key == "hooke")
    assert "spiral spring" in hooke.distinctive_matched
    refound = IdentificationProposal.from_dict(fresh.to_dict())
    assert (
        next(s for s in refound.scores if s.key == "hooke")
        .distinctive_matched
        == hooke.distinctive_matched
    )
    assert refound.to_dict() == fresh.to_dict()


def test_cannot_tell_plain_words():
    proposal = propose_template(IdentificationEvidence())
    assert proposal.plain().startswith(
        "IDENTIFICATION — THE VIDEO COULD NOT BE MATCHED"
    )
    assert identification_warnings(proposal) == [
        "IDENTIFICATION: the video could not be matched to a "
        "practical -- no template was proposed; teacher to choose"
    ]
    assert identification_warnings(None) == []
    assert identification_lines(None) == []


# ------------------------------------------------------- structuring


def test_draft_carries_the_identification_warning():
    """The draft keeps its own template: the identification only
    adds a warning, it never changes what the draft is built
    from."""
    from mimforge.structuring import build_draft

    template = load_template("hooke")
    transcript = Transcript(segments=[], engine="faster-whisper")
    recorded = IdentificationProposal.from_dict(
        _stage_d_recorded()["proposal"]
    )
    draft = build_draft(template, transcript, identification=recorded)
    assert draft.template_id == "waec-physics-hooke-law"
    assert any(
        "IDENTIFICATION: this video looks like" in line
        for line in draft.warnings
    )
    assert any("NOT changed" in line for line in draft.warnings)
    # And with no identification given, no warning is added.
    plain = build_draft(template, transcript)
    assert not any(
        "IDENTIFICATION" in line for line in plain.warnings
    )


# ------------------------------------------------------- import wiring
#
# The import path records the LOCAL proposal (it sends nothing)
# in the draft's warnings, the demonstration record and the
# import report -- the teacher sees it, the template is unchanged
# by it. The harness below mirrors test_episodes.py's: a stub
# transcript narrating a pendulum, the synthetic reference clip.


def test_import_records_the_local_proposal(tmp_path, monkeypatch):
    pytest.importorskip("PySide6", reason="PySide6 not installed")
    import subprocess as _subprocess

    from PySide6.QtWidgets import QApplication, QFileDialog

    from mimforge.ui.main_window import SECTIONS, MainWindow

    app = QApplication.instance() or QApplication([])
    assert app is not None
    window = MainWindow(projects_dir=tmp_path / "projects")
    panel = window.projects_panel
    panel.template_combo.setCurrentIndex(
        panel.template_combo.findData("pendulum")
    )
    panel.title_edit.setText("Pendulum Class")
    panel.create_button.click()
    assert window.current_project is not None

    class _StubTranscriber:
        def transcribe(self, audio_path):
            return Transcript(
                segments=[
                    TranscriptSegment(
                        0.0,
                        4.0,
                        "Set up the stand, clamp the thread and measure "
                        "the length from the pivot to the centre.",
                    ),
                    TranscriptSegment(
                        4.0,
                        8.0,
                        "Displace it through a small angle and release "
                        "without a push, then time twenty oscillations.",
                    ),
                ],
                language="en",
                engine="stub",
                model="stub",
            )

    window.transcriber = _StubTranscriber()
    videos = (
        Path(__file__).resolve().parents[1]
        / "experiments"
        / "pendulum_proof"
        / "output"
        / "videos"
    )
    clip = tmp_path / "demo_with_audio.mp4"
    _subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-i", str(videos / "demo_L090cm.mp4"),
            "-f", "lavfi", "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-shortest", "-c:v", "copy", "-c:a", "aac",
            str(clip),
        ],
        check=True,
        timeout=120,
    )
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        staticmethod(lambda *a, **k: (str(clip), "")),
    )
    window.author_panel.import_button.click()
    assert "DEMONSTRATION IMPORTED" in (
        window.author_panel.import_status_label.text()
    )
    # The proposal is SHOWN in the import-status area, not only
    # recorded: the teacher reads the one-line verdict there.
    assert (
        "IDENTIFICATION — THE VIDEO COULD NOT BE MATCHED TO A "
        "PRACTICAL"
        in window.author_panel.import_status_label.text()
    )
    # The local proposal is recorded -- and for this evidence it
    # is honestly "cannot tell": the words and the motion point at
    # the pendulum, but no apparatus was identified on vision, so
    # the apparatus bar (the primary signal) vetoes the proposal
    # rather than letting words alone force a template.
    recorded = window.last_import_report["identification"]
    assert recorded["status"] == "cannot_tell"
    assert recorded["template_key"] is None
    assert recorded["worker_status"] == "not_asked"
    stored = window.current_project.get_record(
        "demonstration", "current"
    )
    assert stored is not None
    assert stored["identification"] == recorded
    draft = window.current_project.get_record("draft", "current")
    assert draft is not None
    assert draft["template_id"] == "waec-physics-simple-pendulum"
    assert any(
        "IDENTIFICATION: the video could not be matched" in line
        for line in draft["warnings"]
    )
    window.close()


# ------------------------------------------------------------ helpers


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


def _build_blueprint(template_data, **overrides):
    db = PartsDB()
    part_ids = build_gantry(PARAMS).part_ids
    tier_boms = {
        tier: generate_bom(db, tier, part_ids) for tier in TIERS
    }
    assessment = build_assessment(template_data)
    assessment.design_fingerprint = fingerprint_design(PARAMS)
    risk.sign(assessment, "Ada Teacher")
    kwargs = dict(
        project_title="Identification Test Bench",
        template_data=template_data,
        params=PARAMS,
        tier_boms=tier_boms,
        assessment=assessment,
        code=generate_checked_code(template_data, PARAMS),
    )
    kwargs.update(overrides)
    return blueprint.build_blueprint_html(**kwargs)


# ------------------------------------------------- Worker retry + hints


def _ok_hooke_analysis():
    return AnalyseVideoResult(
        status="ok",
        analysis=VideoAnalysis(
            apparatus=(
                AnalysedApparatus(name="retort stand"),
                AnalysedApparatus(name="spiral spring"),
                AnalysedApparatus(name="metre rule"),
                AnalysedApparatus(name="slotted mass"),
                AnalysedApparatus(name="stopwatch"),
            ),
            sequence=(
                "Attach masses to a vertical spring, measure the "
                "extension with a metre rule."
            ),
        ),
    )


def test_worker_retry_on_unavailable_then_ok():
    """One automatic retry on Worker unavailable: a client that
    fails once and then answers refines the proposal, and the
    evidence names that the analysis was tried twice. A retry
    does not double-count against the daily cap (the service
    counts only ok results) -- that is a service property, pinned
    by the service's own tests; this test pins the client-side
    retry itself."""

    class _FlakyClient:
        def __init__(self):
            self.calls = 0

        def analyse(self, frames, duration_s, hints=None):
            self.calls += 1
            if self.calls == 1:
                return AnalyseVideoResult(status="unavailable")
            return _ok_hooke_analysis()

    client = _FlakyClient()
    refined = refine_with_worker(
        IdentificationEvidence(
            transcript_text=_stage_d_transcript().full_text,
            motion="static",
        ),
        sampled_frames=[{"t": 0.0, "jpeg_b64": "AAAA"}],
        duration_s=70.0,
        analyse_client=client,
    )
    assert client.calls == 2
    assert refined.worker_status == "ok"
    assert refined.worker_attempts == 2
    assert refined.status == "proposed"
    assert refined.template_key == "hooke"
    assert any(
        "tried 2 times" in line for line in refined.evidence_list
    )


def test_worker_retry_exhausted_keeps_local_proposal():
    """A client that stays unavailable is tried the full retry
    budget (MAX_WORKER_ATTEMPTS logical attempts) and then the
    local proposal stands, with the attempts named."""

    class _DeadClient:
        def __init__(self):
            self.calls = 0

        def analyse(self, frames, duration_s, hints=None):
            self.calls += 1
            return AnalyseVideoResult(status="unavailable")

    client = _DeadClient()
    local = propose_template(
        IdentificationEvidence(
            transcript_text=_stage_d_transcript().full_text,
            motion="static",
        )
    )
    refined = refine_with_worker(
        IdentificationEvidence(
            transcript_text=_stage_d_transcript().full_text,
            motion="static",
        ),
        sampled_frames=[{"t": 0.0, "jpeg_b64": "AAAA"}],
        duration_s=70.0,
        analyse_client=client,
    )
    assert client.calls == 3
    assert refined.worker_status == "unavailable"
    assert refined.worker_attempts == 3
    assert refined.template_key == local.template_key
    assert refined.confidence == local.confidence
    assert any(
        "tried 3 times" in line for line in refined.evidence_list
    )


def test_worker_invalid_response_uses_full_retry_budget():
    """An unusable reply (invalid_response) is retried up to the
    full budget: s07 died on a single unusable reply, and
    Prince's 2026-12-12 order is that the full retry budget is
    used across the stations before the app answers from
    recovered evidence."""

    class _BadClient:
        def __init__(self):
            self.calls = 0

        def analyse(self, frames, duration_s, hints=None):
            self.calls += 1
            return AnalyseVideoResult(status="invalid_response")

    client = _BadClient()
    refined = refine_with_worker(
        _stage_d_evidence(),
        sampled_frames=[{"t": 0.0, "jpeg_b64": "AAAA"}],
        duration_s=70.0,
        analyse_client=client,
    )
    assert client.calls == 3
    assert refined.worker_status == "invalid_response"
    assert refined.worker_attempts == 3
    assert any(
        "tried 3 times" in line for line in refined.evidence_list
    )


def test_worker_hints_name_no_library_template():
    """The hints sent to the Worker are neutral: they name no
    library template title, so the station must report what it
    SAW rather than guess from a named list. The old hints named
    every template title -- a station that guesses the practical
    from a named list cannot be trusted to have seen it."""

    class _CapturingClient:
        def __init__(self):
            self.hints = None

        def analyse(self, frames, duration_s, hints=None):
            self.hints = hints
            return _ok_hooke_analysis()

    client = _CapturingClient()
    refine_with_worker(
        _stage_d_evidence(),
        sampled_frames=[{"t": 0.0, "jpeg_b64": "AAAA"}],
        duration_s=70.0,
        analyse_client=client,
    )
    assert client.hints is not None
    assert "Name only the apparatus you can see" in client.hints
    for title in (
        "Hooke",
        "pendulum",
        "density",
        "optics",
        "moments",
        "titration",
        "electrolysis",
    ):
        assert title not in client.hints


# ------------------------------------------------------- transcript recall


def test_transcript_recall_discriminates_on_density_rerun():
    """F3: IDF-weighted recall breaks the old saturation. On the
    density re-run evidence the density transcript score is
    0.972 while Hooke scores 0.613 and the pendulum 0.289 --
    the narration names density's words, not Hooke's. The old
    plain-overlap score put all five templates at 0.695-0.749
    on the same kind of evidence, so the transcript could not
    tell them apart."""
    scores = {
        s.key: s
        for s in score_templates(_density_rerun_evidence())
    }
    assert scores["density"].transcript == pytest.approx(0.972)
    assert scores["hooke"].transcript == pytest.approx(0.613)
    assert scores["pendulum"].transcript == pytest.approx(0.289)


def test_transcript_recall_discriminates_on_optics_and_pendulum():
    """The same discrimination on the other two recorded
    evidences: optics 1.0 against Hooke 0.062, pendulum 1.0
    against Hooke 0.114 -- the recall follows the words the
    narration actually uses."""
    optics = IdentificationEvidence(
        transcript_text=OPTICS_TRANSCRIPT,
        worker_apparatus=OPTICS_WORKER_APPARATUS,
        worker_sequence=OPTICS_WORKER_SEQUENCE,
        motion="static",
    )
    scores = {s.key: s for s in score_templates(optics)}
    assert scores["optics"].transcript == 1.0
    assert scores["hooke"].transcript == pytest.approx(0.062)
    pendulum = IdentificationEvidence(
        transcript_text=(
            "Time twenty oscillations of the pendulum bob. "
            "Release the bob and start the stopwatch as it passes "
            "the centre. Count twenty swings."
        ),
        worker_apparatus=(
            "pendulum bob",
            "thread",
            "retort stand",
            "stopwatch",
        ),
        worker_sequence=(
            "The bob swings from a thread and the tutor times "
            "twenty oscillations with a stopwatch."
        ),
        motion="periodic",
        period_s=1.9,
    )
    scores = {s.key: s for s in score_templates(pendulum)}
    assert scores["pendulum"].transcript == 1.0
    assert scores["hooke"].transcript == pytest.approx(0.114)


def test_transcript_alone_never_proposes():
    """A generic narration can score high on transcript recall
    alone (the words are ordinary instructional words several
    templates share), but it cannot propose: the apparatus bar
    (0.25) and the HIGH bar still apply, and no apparatus was
    named. The transcript is one signal, never the decision."""
    evidence = IdentificationEvidence(
        transcript_text=(
            "This is the experiment. Watch carefully as I show "
            "you what happens. It is very interesting and you "
            "can see it clearly."
        ),
        motion="static",
    )
    proposal = propose_template(evidence)
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None


def test_degenerate_transcript_halves_the_transcript_score():
    """A looped transcription -- the same word or phrase
    repeated -- halves the transcript score: a stuck
    transcription loop is not evidence repeated. A genuine
    counting run (distinct integers) is not degenerate and is
    not penalised."""
    looped = IdentificationEvidence(
        transcript_text=(
            "the spring the spring the spring the spring "
            "the spring the spring the spring the spring"
        ),
        worker_apparatus=("spiral spring",),
        motion="static",
    )
    once = IdentificationEvidence(
        transcript_text="the spring",
        worker_apparatus=("spiral spring",),
        motion="static",
    )
    looped_hooke = next(
        s for s in score_templates(looped) if s.key == "hooke"
    )
    once_hooke = next(
        s for s in score_templates(once) if s.key == "hooke"
    )
    assert looped_hooke.transcript == pytest.approx(
        once_hooke.transcript * 0.5
    )
    assert looped_hooke.transcript == pytest.approx(0.5)
    counting = IdentificationEvidence(
        transcript_text=(
            "one, two, three, four, five, six, seven, eight, "
            "nine, ten, eleven, twelve, thirteen"
        ),
        worker_apparatus=("stopwatch",),
        motion="periodic",
        period_s=1.9,
    )
    scores = {s.key: s for s in score_templates(counting)}
    # The counting run is not degenerate: the pendulum's
    # transcript score is not halved by it.
    assert scores["pendulum"].transcript > 0.5


# ------------------------------------------------- cause-effect bleed (sweep)
#
# 2026-12-11 sweep fix: generic inferred EFFECTs bled into videos
# that do not have the apparatus they name -- "The liquid level
# rises" on solid yam slices, solid wax flakes and water down a
# drain; "The spring extends further" in paint rolling (no
# spring); "Current flows and the meter readings change" in an
# iPhone screen repair (no meter). An inferred effect fires
# ONLY when its required apparatus/material is actually present
# in the step's apparatus refs or wording; when in doubt it does
# not fire -- the effect stays absent for the teacher rather
# than wrong.


@pytest.mark.parametrize(
    "title,wording,refs,forbidden",
    [
        # s35 paint rolling: no spring anywhere.
        (
            "Roll paint onto the wall",
            "Place the roller in the tray and load it with paint, "
            "then roll it onto the wall",
            ("paint roller", "paint tray"),
            "The spring extends further",
        ),
        # s37 iPhone screen repair: no meter, no circuit.
        (
            "Connect the new screen",
            "Disconnect the battery and connect the new screen cable",
            ("smartphone", "plastic pry tool", "screwdriver",
             "tweezers", "phone box"),
            "Current flows and the meter readings change",
        ),
        # s25 pound yam: solid yam slices into a mortar.
        (
            "Pour yam into the mortar",
            "Pour the cut yam slices into the mortar",
            ("cooking pot", "mortar and pestle"),
            "The liquid level rises in the receiving vessel",
        ),
        # s54 candle making: solid wax flakes into a jar.
        (
            "Pour wax flakes into the jar",
            "Pour the solid wax flakes into the glass jar",
            ("glass jars", "wax melter pot", "metal pouring pitcher"),
            "The liquid level rises in the receiving vessel",
        ),
        # Water down a drain: no receiving vessel, no level.
        (
            "Pour the water away",
            "Pour the used water into the drain",
            ("sink",),
            "The liquid level rises in the receiving vessel",
        ),
        # s16: "the weight hangs from the balance" with no
        # balance in the video.
        (
            "Hang the weight",
            "Hang the weight from the stand",
            ("retort stand",),
            "The weight hangs from the balance",
        ),
    ],
)
def test_inferred_effect_does_not_bleed_without_its_apparatus(
    title, wording, refs, forbidden
):
    pair = extract_cause_effect(
        title=title, wording=wording, apparatus_refs=refs
    )
    assert pair.effect != forbidden
    assert pair.source == "absent"
    assert pair.effect == ""


def test_bleed_case_through_the_step_dict_path():
    # The builder-facing path (cause_effect_for_step) bleeds
    # the same way, so the regression is pinned there too.
    pair = cause_effect_for_step(
        {
            "title": "Roll paint onto the wall",
            "narration": "Place the roller in the tray and load "
            "it with paint, then roll it onto the wall",
            "motion_primitives": [{"type": "translate"}],
            "apparatus_refs": ("paint roller", "paint tray"),
        }
    )
    assert pair["effect"] == ""
    assert pair["source"] == "absent"


@pytest.mark.parametrize(
    "title,wording,refs,effect",
    [
        (
            "Pour water into beaker",
            "clear liquid poured into graduated beaker",
            ("beaker",),
            "The liquid level rises in the receiving vessel",
        ),
        (
            "Add mass to increase to 1.5 N",
            "Hands place further mass on hanger",
            ("helical spring",),
            "The spring extends further",
        ),
        (
            "Connect the circuit",
            "Connect the battery to the circuit and switch on",
            ("voltmeter", "battery", "wires"),
            "Current flows and the meter readings change",
        ),
        (
            "Suspend weight from spring balance",
            "Attach metal weight to hook of clamped spring balance",
            ("spring balance",),
            "The weight hangs from the balance",
        ),
    ],
)
def test_inferred_effect_still_fires_with_its_apparatus_present(
    title, wording, refs, effect
):
    pair = extract_cause_effect(
        title=title, wording=wording, apparatus_refs=refs
    )
    assert pair.source == "teacher_confirm"
    assert pair.effect == effect


def test_stated_outcome_is_never_overwritten_by_an_inference():
    # s37's real effect -- the battery and logic board exposed
    # -- is the step's own stated outcome: it must survive even
    # when the wording would otherwise trigger the current
    # inference.
    pair = extract_cause_effect(
        title="Connect the new screen",
        wording="Disconnect the battery and connect the new screen cable",
        apparatus_refs=("smartphone", "screwdriver"),
        expected_observation="Battery and logic board exposed",
    )
    assert pair.source == "recovered"
    assert pair.effect == "Battery and logic board exposed"
