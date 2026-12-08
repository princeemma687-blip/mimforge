"""Practical identification (Prince's order, 2026-12-07): the app
proposes the template a video shows -- or says plainly it cannot
tell -- and never forces a template's worked table onto the wrong
video.

Pins:
- (a) the Stage D clip (the helical-spring practical, recorded
  live through the Muse station) identifies as Hooke, while the
  blueprint still states in plain words that the video
  contributed no measurement. Recorded fixture scores are
  HISTORICAL -- they were scored against the library as it then
  stood -- so a live re-score against today's five-template
  library legitimately differs, and the tests say both numbers
  plainly instead of pretending they are the same;
- (a2) the Stage E density and optics clips, which could not be
  matched when no template for them existed, now propose
  density and optics at HIGH from their recorded Worker
  evidence;
- (b) a deliberately mismatched case (titration signals offered
  against the Hooke template, and pendulum evidence offered
  against the Hooke template) refuses / returns "cannot tell"
  rather than forcing Hooke;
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


def test_stage_d_clip_identifies_as_hooke():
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
    # five-template library still proposes Hooke, now at 0.86
    # HIGH: the spiral spring is distinctive again (a spring
    # balance no longer steals it by sharing the word "spring")
    # and the marker-disc filming aid no longer dilutes the
    # apparatus score, so every durable Hooke item matched.
    proposal = propose_template(_stage_d_evidence())
    assert proposal.status == "proposed"
    assert proposal.template_key == "hooke"
    assert proposal.template_id == "waec-physics-hooke-law"
    assert proposal.confidence == pytest.approx(0.86)
    assert proposal.band == "HIGH"
    assert proposal.worker_status == "not_asked"
    # Hooke leads by a real margin, on apparatus: the spring and
    # the slotted masses are what tell it from the pendulum.
    hooke = next(s for s in proposal.scores if s.key == "hooke")
    assert hooke.apparatus == 1.0
    assert "spiral spring" in hooke.matched_apparatus
    assert "slotted masses with hanger" in hooke.matched_apparatus
    assert list(hooke.distinctive_matched) == ["spiral spring"]
    margin = proposal.confidence - max(
        s.combined for s in proposal.scores if s.key != "hooke"
    )
    assert margin >= 0.08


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
    tops the scores at 0.53, below the 0.70 HIGH bar, with only
    a 0.07 margin. (The corrected static re-run below proposes
    density.)"""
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
    assert pendulum.apparatus == pytest.approx(0.111)
    density = next(s for s in proposal.scores if s.key == "density")
    assert "spring balance" in density.distinctive_matched
    assert density.combined == pytest.approx(0.531)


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
    recorded evidence proposes DENSITY at 0.73 HIGH: the spring
    balance and beaker the station named are density's alone,
    and the consumables (water, liquid L) and the marker disc
    do not dilute its apparatus score. Hooke still scores on
    the shared stand and masses, but with nothing distinctive
    matched it cannot be proposed."""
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
    assert proposal.confidence == pytest.approx(0.73)
    assert proposal.band == "HIGH"
    density = next(s for s in proposal.scores if s.key == "density")
    assert density.apparatus == pytest.approx(0.789)
    assert "spring balance" in density.distinctive_matched
    assert "beaker" in density.distinctive_matched
    assert "water" not in density.matched_apparatus
    assert "liquid L" not in density.matched_apparatus
    assert "marker disc" not in density.matched_apparatus
    hooke = next(s for s in proposal.scores if s.key == "hooke")
    assert hooke.combined == pytest.approx(0.572)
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
    OPTICS at 0.84 HIGH, apparatus 1.0 on the durable items
    alone -- the consumable white paper and pencil the station
    also named are not identification apparatus and are not
    matched, though they remain in the practical."""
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
    assert proposal.confidence == pytest.approx(0.84)
    assert proposal.band == "HIGH"
    optics = next(s for s in proposal.scores if s.key == "optics")
    assert optics.apparatus == 1.0
    assert list(optics.matched_apparatus) == [
        "glass block",
        "optical pins",
        "ruler",
        "protractor",
    ]
    assert list(optics.distinctive_matched) == list(
        optics.matched_apparatus
    )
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
    _names_match -- never by a shared token. The spring balance
    does not steal the spiral spring's distinctiveness (each
    is carried by one template alone), while genuinely shared
    apparatus keeps df above 1: slotted mass == slotted masses
    with hanger (density + Hooke), thread == thread loops
    (density + pendulum + moments), and the retort stand and
    metre rule are each carried by three templates."""
    profiles = _load_profiles()
    assert {p.key for p in profiles} == {
        "density",
        "hooke",
        "moments",
        "optics",
        "pendulum",
    }
    assert _df("spring balance", profiles) == 1
    assert _df("spiral spring", profiles) == 1
    assert _df("slotted mass", profiles) == 2
    assert _df("slotted masses with hanger", profiles) == 2
    assert _df("thread", profiles) == 3
    assert _df("thread loops", profiles) == 3
    assert _df("retort stand with clamp", profiles) == 3
    assert _df("metre rule", profiles) == 3
    assert _df("known mass", profiles) == 1
    assert _df("glass block", profiles) == 1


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
    # motion_from_track agrees: a track with no period is static.
    assert motion_from_track(track=object(), periodic=None) == "static"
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
    """No registered template is a titration: with no candidate
    in mind either, the answer is still "cannot tell"."""
    proposal = propose_template(_titration_evidence())
    assert proposal.status == "cannot_tell"
    assert proposal.template_key is None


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
    # pendulum, at 0.746 HIGH in the five-template library.
    free = propose_template(evidence)
    assert free.status == "proposed"
    assert free.template_key == "pendulum"
    assert free.confidence == pytest.approx(0.746)
    assert free.band == "HIGH"
    # Against Hooke it refuses.
    against = propose_template(evidence, candidate="hooke")
    assert against.status == "cannot_tell"
    assert against.template_key is None
    assert "pendulum" in against.reason.lower() or "Pendulum" in against.reason


def test_candidate_agreement_is_kept():
    """A candidate the evidence DOES support is proposed, with
    the agreement noted -- the candidate path is not a blanket
    refusal."""
    proposal = propose_template(_stage_d_evidence(), candidate="hooke")
    assert proposal.status == "proposed"
    assert proposal.template_key == "hooke"
    assert any(
        "agrees with the teacher" in line
        for line in proposal.evidence_list
    )


def test_unknown_candidate_cannot_tell():
    proposal = propose_template(
        _stage_d_evidence(), candidate="titration"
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
    """A metre rule alone is carried by three of the five
    templates (Hooke, moments, pendulum): it scores a little
    apparatus for each carrier and nothing for density or
    optics, but it is distinctive of none of them, so it can
    never ground a proposal -- "cannot tell"."""
    evidence = IdentificationEvidence(
        worker_apparatus=("metre rule",), motion="none"
    )
    scores = {s.key: s for s in score_templates(evidence)}
    for key in ("hooke", "moments", "pendulum"):
        assert scores[key].apparatus > 0.0
        assert list(scores[key].matched_apparatus) == ["metre rule"]
    for key in ("density", "optics"):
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
    assert hooke.combined == pytest.approx(0.648)
    assert hooke.apparatus == pytest.approx(0.545)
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
    sentence, static motion -- scores Hooke 0.497, below the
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
