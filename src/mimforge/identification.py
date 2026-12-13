"""Practical identification: which template a video shows, if any.

Prince's order (2026-12-07): the app must work directly on random
videos -- upload an arbitrary practical video and the app identifies
the practical itself, instead of the teacher having to pick the
template first.

What this module does, and what it never does:

- It PROPOSES a template. A proposal is a suggestion the teacher
  confirms; it never silently applies a template, never changes the
  project's template, never supplies measured rows, and never
  overrides an existing honest refusal (a failed track, a refused
  period, a verification that says the video contributed no
  measurement). Where identification conflicts with a refusal, the
  refusal wins: the proposal carries the refusal's note, and a
  low-confidence proposal is labelled as low confidence everywhere
  it appears.
- It scores every REGISTERED template (``templates.list_templates``)
  from the template DATA itself -- apparatus lists, step titles and
  narrations -- so a new template joins the scoring automatically.
  No practical-specific knowledge is hard-coded here: the scorer
  knows three generic signal kinds, never any one practical's
  apparatus by name.

Signals, in order (the task's order):

1. APPARATUS (weight 0.50) -- the strongest identifier. The
   evidence is the apparatus named for the video: the Muse
   ``/ai/analyse-video`` station's apparatus list when the Worker
   is configured (vision over sampled frames), plus apparatus
   names the narration itself speaks. Each template item is scored
   by how distinctively it is evidenced: an item shared by every
   template (a metre rule) is worth nothing as a discriminator,
   while an item only one template carries is worth the most
   (inverse-document-frequency over the registry). An item
   evidenced only by spoken words counts half -- speech is weaker
   evidence than vision. Identification apparatus is DURABLE
   apparatus only: consumable materials (water, liquid L, white
   paper, a pencil) and marker-disc filming aids are excluded
   from a template's identification apparatus in
   :func:`_profile_from_data`. They remain in the practical --
   its full apparatus list, BOM and scene are unchanged -- but
   they do not dilute identification: a consumable every bench
   might carry, or a disc added only so the camera can follow
   the motion, cannot name the practical.
2. TRANSCRIPT (weight 0.30) -- IDF-weighted recall between the
   narration (plus the Worker's procedure summary, which is
   narration about the video too) and the template's own words
   (the same tokeniser as ``structuring``), plus a counting/timing
   detector: a run of counted numbers in the narration favours
   templates whose own steps name timing (time / oscillation /
   period / stopwatch). Counting alone never identifies a
   practical -- it only says the video times something. The
   recall is weighted by inverse document frequency over the
   registry: a rare template word (upthrust, Archimedes) counts
   far more than a word every template shares (mass, measure),
   so a generic lab narration no longer saturates every template
   near 1.0 -- and the score is the weighted fraction of the
   evidence's distinctive words the template covers, scaled so
   covering 0.60 of them is a full match (real teacher speech is
   informal: even the true template covers only ~0.59 of the
   density video's distinctive words, while near-verbatim
   narrations cover 0.85-0.96). A repeated-phrase transcription
   loop (Whisper looping one word) halves the transcript score
   and is named in the evidence: a degenerate transcript is
   unreliable evidence, not a topic match.
3. MOTION (weight 0.20) -- the perception signature: a genuine
   period (``perception.analyse_periodic`` survived its
   three-crossing guard) favours oscillation templates; a track
   with no period favours static-readings templates ONLY when
   there is positive static evidence for it (the track passed
   identity, or the frame-difference signature measured a
   readable, non-periodic scene); a track with no period and no
   such evidence is no evidence either way ("none"), never a
   gift of 0.6 to every static template.

Decision rule -- a proposal is made only when ALL SIX hold:

- combined confidence >= :data:`PROPOSE_MIN_CONFIDENCE` (0.70),
  the HIGH band floor -- a MEDIUM or LOW match is a guess, not
  an identification. The evidence is not strong enough to claim
  a match, so the answer is "cannot tell" and the teacher picks
  the template instead;
- the lead over the runner-up >= :data:`PROPOSE_MIN_MARGIN` (0.08)
  -- two near-tied templates are a coin toss, not a match;
- apparatus score >= :data:`PROPOSE_MIN_APPARATUS` (0.25) -- without
  apparatus evidence the video cannot be told apart, however
  suggestive the words are;
- the leading template has at least one DISTINCTIVE matched
  apparatus item -- an item carried by that template ALONE
  (document frequency 1 across the registry). Apparatus shared
  by several practicals cannot tell them apart: a density video
  shares a retort stand and slotted masses with Hooke's law,
  and shared items alone must never propose a template;
- the proposal band is HIGH -- the combined bar above IS the
  HIGH floor, so no live proposal sits below HIGH;
- MEASURED-QUANTITY VETO: when the evidence says the video
  times oscillations (a counting run, oscillation words, or a
  recovered period) and names no extension/load measurement,
  no static-readings template is proposed at all -- the video
  is timing something, not reading extensions, and the
  apparatus-sharing pair (Hooke's law vs spring oscillation)
  must not be decided by apparatus alone. The veto removes
  static templates from consideration; an oscillation template
  that passes all five bars on its own merits can still be
  proposed, and otherwise the answer is "cannot tell" and the
  video goes the generated route.

Otherwise the proposal is "cannot tell" (``template_key`` None),
with the reason in plain words. A forced wrong template is a
failure; "cannot tell" is a valid, passing outcome.

Confidence bands: HIGH >= 0.70, MEDIUM >= 0.50, LOW >= 0.40.
No live proposal sits below HIGH now -- the proposal bar is the
HIGH floor. The MEDIUM and LOW bands, and the LOW labelling in
:func:`identification_warnings` / :func:`identification_lines`,
stay for old recorded proposals, which must still render honestly.

Worker refinement (:func:`refine_with_worker` /
:func:`identify_video`): the local proposal is scored first; when a
station client is supplied, the ``/ai/analyse-video`` station is
asked about the same sampled frames and its apparatus names are
merged into the evidence and the proposal re-scored. The Worker
never overrides a local refusal and never invents apparatus: a
Worker reply that fails validation is ``invalid_response`` and the
local proposal stands, with the status recorded. Sending frames
off-computer happens ONLY inside :func:`identify_video` /
:func:`refine_with_worker` when the caller passes a client (or the
Worker is configured and the caller asks for it) -- the import
path calls only the local :func:`propose_template`, which sends
nothing. An unconfigured Worker is the honest ``not_set_up``
status and the local proposal stands.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Optional

__all__ = [
    "APPARATUS_WEIGHT",
    "CONFIDENCE_BANDS",
    "CauseEffect",
    "IdentificationEvidence",
    "IdentificationProposal",
    "MOTION_WEIGHT",
    "PROPOSE_MIN_APPARATUS",
    "PROPOSE_MIN_CONFIDENCE",
    "PROPOSE_MIN_MARGIN",
    "TRANSCRIPT_WEIGHT",
    "TemplateScore",
    "build_analyse_client",
    "cause_effect_for_step",
    "cause_effect_summary",
    "extract_cause_effect",
    "identification_lines",
    "identification_warnings",
    "identify_video",
    "motion_from_track",
    "propose_template",
    "refine_with_worker",
    "score_templates",
]

#: Signal weights, in the task's order: apparatus first, then the
#: transcript, then the motion signature.
APPARATUS_WEIGHT = 0.50
TRANSCRIPT_WEIGHT = 0.30
MOTION_WEIGHT = 0.20

#: The proposal bar: all five must hold (see the module docstring).
#: The confidence bar is the HIGH band floor (0.70): a MEDIUM or
#: LOW match is "cannot tell" and the teacher picks the template.
PROPOSE_MIN_CONFIDENCE = 0.70
PROPOSE_MIN_MARGIN = 0.08
PROPOSE_MIN_APPARATUS = 0.25

#: Confidence bands: (lower bound, label). A proposal below the
#: lowest bound is not a proposal at all -- it is "cannot tell".
CONFIDENCE_BANDS: tuple[tuple[float, str], ...] = (
    (0.70, "HIGH"),
    (0.50, "MEDIUM"),
    (0.40, "LOW"),
)

#: The plain-words line the blueprint carries whenever the video
#: contributed no measurement. The worked values are the
#: template's worked example, never measurements from the video.
NO_MEASUREMENT_LINE = (
    "The video contributed no measurement to this blueprint -- "
    "the worked values are the template's worked example, not "
    "measurements from the video."
)

#: Words that name timing in a template's own steps. A counting
#: run in the narration favours only templates that name timing
#: themselves. Bare "time" is deliberately NOT here: "repeat ...
#: each time" is repetition language, not timing -- a template
#: earns the counting bonus by naming the timed thing
#: (oscillation / swing / period) or the timing itself
#: (stopwatch / count / timing). The words are STEMMED forms:
#: the scorer compares stemmed tokens, so a plural here would
#: never match ("oscillations" stems to "oscillation").
_TIMING_TOKENS = frozenset(
    "timing timed stopwatch oscillation oscillate "
    "swing period periodic count counting".split()
)
#: Words that name oscillation in a template's own steps. A
#: genuine period favours these templates; a static track
#: favours the rest. Stemmed forms, as above.
_OSCILLATION_TOKENS = frozenset(
    "oscillation oscillate swing period periodic".split()
)
#: Words that name an extension/load measurement -- the
#: measured quantity Hooke's law (and only Hooke's law among
#: the static templates) is read from. When the evidence times
#: oscillations and names none of these, the measured-quantity
#: veto (F1) applies: no static template is proposed.
#: Stemmed forms ("stretched"/"stretching" are listed
#: literally: the stemmer strips a plural "s" but not
#: "ed"/"ing").
_EXTENSION_TOKENS = frozenset(
    "extension load stretch stretched "
    "stretching elongation elongate".split()
)

#: The transcript recall scale: the weighted fraction of the
#: evidence's distinctive words a template covers is divided by
#: this, so covering this fraction is a full (1.0) transcript
#: match. Calibrated on the recorded evidence: near-verbatim
#: narrations cover 0.85-0.96 of their template's distinctive
#: words, while the weakest true positive -- the density video's
#: informal teacher speech -- covers 0.59. A generic lab
#: narration covers far less of any one template.
_TRANSCRIPT_RECALL_SCALE = 0.60
#: A degenerate transcript (a transcription loop) halves the
#: transcript score: the words are unreliable evidence.
_DEGENERATE_TRANSCRIPT_FACTOR = 0.5

_STOPWORDS = frozenset(
    "a an the and or of to in on at for with from by is are was were be "
    "been it its this that these those we you he she they i my our your "
    "so then now first next after before when while as do does did will "
    "would can could should must not no yes if".split()
)

_TOKEN = re.compile(r"[a-z0-9]+")
_INTEGER = re.compile(r"\b\d+\b")
#: A run of this many consecutive integers in the narration counts
#: as counting/timing language.
_COUNT_RUN = 8


def _stem(word: str) -> str:
    """A crude plural stem, applied identically on both sides of
    every match, so "masses" and "mass" compare equal. A word
    ending in "ss" keeps it: stripping one "s" from "mass" would
    give "mas", which matches nothing -- the stemmer must never
    break the word it is meant to join."""
    if word.endswith("ss"):
        return word
    if len(word) > 4 and word.endswith("es"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s"):
        return word[:-1]
    return word


def _tokens(text: str) -> set[str]:
    """The structuring tokeniser: lower-cased words without
    stopwords. Numbers stay -- a counted "20" is evidence.
    Single-character tokens are dropped: they are contraction
    fragments ("s" from "that's", "t" from "don't"), never
    words -- and one of them once matched a template item by
    accident ("s" naming the density solid "solid S" from a
    transcript that never says "solid")."""
    return {
        _stem(word)
        for word in _TOKEN.findall((text or "").lower())
        if word not in _STOPWORDS and len(word) > 1
    }


def _word_tokens(text: str) -> set[str]:
    """Topic tokens for overlap scoring: the structuring tokens
    minus pure numbers. Numbers are judged separately, by the
    counting run -- a counted "16" matching a template's "16 cm"
    is coincidence, not topic (see ``score_templates``)."""
    return {token for token in _tokens(text) if not token.isdigit()}


def _normalised(text: str) -> str:
    """One lower-cased string with runs of non-letters collapsed,
    for substring matching ("retort stand" inside
    "retort stand with clamp")."""
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _ordered_words(text: str) -> list[str]:
    """The stemmed, stopword-free words of a name, in order --
    for whole-word containment ("retort stand" inside "retort
    stand with clamp", "slotted mass" inside "slotted masses
    with hanger")."""
    return [
        _stem(word)
        for word in _TOKEN.findall((text or "").lower())
        if word not in _STOPWORDS
    ]


def _contains_run(needles: list[str], haystack: list[str]) -> bool:
    """True when ``needles`` appears as one contiguous run
    inside ``haystack`` (or the two lists are equal)."""
    if not needles or not haystack or len(needles) > len(haystack):
        return False
    return any(
        haystack[start : start + len(needles)] == needles
        for start in range(len(haystack) - len(needles) + 1)
    )


#: Apparatus vocabulary aliases: what the Worker (or a teacher)
#: calls a thing, against the name the library template carries.
#: Applied to both sides before any match, so "drawing pins"
#: names the template's "optical pins" and a "ruler" names the
#: "metre rule". Each alias is a whole-word phrase, applied only
#: when the canonical name is not already there, so the map is
#: idempotent ("pendulum bob" never becomes "pendulum pendulum
#: bob"). Deliberately NOT here: "scale" (a weighing scale is
#: not a measuring rule -- the word is ambiguous and must not
#: merge them), "stopwatch" / "stop clock" (the same instrument,
#: but aliasing would merge their document frequencies and
#: weaken the pendulum stopwatch's distinctiveness).
_APPARATUS_ALIASES: tuple[tuple[str, str], ...] = (
    # Multi-word phrases first: "metre ruler" must alias whole,
    # before the "ruler" alias can see the "ruler" inside it.
    ("drawing pins", "optical pins"),
    ("drawing pin", "optical pin"),
    ("metre ruler", "metre rule"),
    ("meter rule", "metre rule"),
    ("helical spring", "spiral spring"),
    ("ruler", "metre rule"),
    ("string", "thread"),
    ("bob", "pendulum bob"),
)


def _aliased_name(name: str) -> str:
    """``name`` with every alias phrase replaced by its
    canonical name (whole words only, canonical-first so a name
    that already says it is left alone)."""
    normalised = _normalised(name)
    for alias, canonical in _APPARATUS_ALIASES:
        if re.search(
            r"\b" + re.escape(canonical) + r"\b", normalised
        ):
            continue
        replaced = re.sub(
            r"\b" + re.escape(alias) + r"\b",
            canonical,
            normalised,
        )
        if replaced != normalised:
            normalised = replaced
    return normalised


def _names_match(item_name: str, evidence_name: str) -> bool:
    """True when an evidence name names the same apparatus as a
    template item: one name contains the other as a run of whole
    stemmed words, or the evidence names more than half of the
    item's own words.

    The containment is on WHOLE WORDS, never bare substrings: a
    bare substring match lets any short word hide inside a longer
    one -- the density video's Worker named a "pen", and "pen"
    is a substring of "pendulum", so the pendulum's "pendulum
    bob" was counted as matched apparatus the evidence never
    named (Wave 2). And the token overlap must cover more than
    half of the ITEM's words, not merely half of the smaller
    side: one shared generic word is not a naming -- "spring
    balance" shares only "spring" with "spiral spring", and
    "slotted mass" shares only "mass" with "known mass", so
    neither counts as the evidence naming the item. A spring
    balance is NOT a spiral spring. Conversely, a name that
    contains the other whole IS the same apparatus: "slotted
    mass" is "slotted masses with hanger", and "thread" is
    "thread loops" (though "inextensible thread" does not name
    "thread loops" -- the shared word is only half of that
    item's name). Both names go through the apparatus alias map
    first ("drawing pins" is "optical pins", a "ruler" is a
    "metre rule"), so the Worker naming a thing by its bench
    name still matches the template's name for it."""
    item = _aliased_name(item_name)
    evidence = _aliased_name(evidence_name)
    if not item or not evidence:
        return False
    item_words = _ordered_words(item)
    evidence_words = _ordered_words(evidence)
    if _contains_run(item_words, evidence_words) or _contains_run(
        evidence_words, item_words
    ):
        return True
    item_tokens = _tokens(item)
    evidence_tokens = _tokens(evidence)
    if not item_tokens or not evidence_tokens:
        return False
    overlap = item_tokens & evidence_tokens
    return len(overlap) / len(item_tokens) > 0.5


def _counting_run(text: str) -> Optional[tuple[int, int]]:
    """A run of >= :data:`_COUNT_RUN` consecutive integers in the
    text (``1, 2, 3, ...``), as (first, last), or None."""
    numbers = [int(match) for match in _INTEGER.findall(text or "")]
    run_start = None
    run_prev = None
    for number in numbers:
        if run_prev is not None and number == run_prev + 1:
            if run_start is None:
                run_start = run_prev
        else:
            if run_start is not None and run_prev is not None:
                if run_prev - run_start + 1 >= _COUNT_RUN:
                    return (run_start, run_prev)
            run_start = None
        run_prev = number
    if (
        run_start is not None
        and run_prev is not None
        and run_prev - run_start + 1 >= _COUNT_RUN
    ):
        return (run_start, run_prev)
    return None


# ------------------------------------------------------------- templates


@dataclass
class _TemplateProfile:
    """One registered template, reduced to what the scorer reads:
    its apparatus, its words, and which motion shape it expects."""

    key: str  # registry name, e.g. "hooke"
    template_id: str
    title: str
    apparatus: tuple[str, ...] = ()
    text_tokens: frozenset = frozenset()
    is_static: bool = False
    is_oscillation: bool = False
    has_timing: bool = False


def _is_identification_apparatus(item: dict) -> bool:
    """True when a template apparatus item is DURABLE apparatus
    the identification scorer may use. Consumable materials
    (``consumable: true`` -- water, liquid L, white paper, a
    pencil) and marker-disc filming aids are not: they remain
    in the practical, its BOM and its scene, but they do not
    dilute identification, because a material any bench might
    carry, or a disc added only so the camera can follow the
    motion, cannot name the practical. Applied consistently to
    every template, whatever practical it describes."""
    if item.get("consumable"):
        return False
    return not _contains_run(
        ["marker", "disc"], _ordered_words(str(item.get("name", "")))
    )


def _profile_from_data(name: str, data: dict) -> _TemplateProfile:
    practical = data.get("practical") or {}
    items = [
        item
        for item in practical.get("apparatus") or []
        if isinstance(item, dict) and str(item.get("name", "")).strip()
    ]
    # Identification apparatus is durable apparatus only (see
    # _is_identification_apparatus). The full apparatus list is
    # untouched in the template data itself -- BOM, scene and
    # steps still carry the consumables and the marker disc --
    # and its names still join the transcript words below, so
    # excluding an item here changes only the apparatus signal,
    # never what the practical is.
    apparatus = tuple(
        str(item.get("name", ""))
        for item in items
        if _is_identification_apparatus(item)
    )
    all_apparatus = tuple(str(item.get("name", "")) for item in items)
    words: list[str] = [practical.get("title", "")]
    for step in data.get("steps") or []:
        if not isinstance(step, dict):
            continue
        for field_name in (
            "title",
            "narration",
            "expected_observation",
            "check_question",
        ):
            value = step.get(field_name)
            if isinstance(value, str):
                words.append(value)
        for ref in step.get("apparatus_refs") or []:
            words.append(str(ref))
    words.extend(all_apparatus)
    text = " ".join(words)
    tokens = _tokens(text)
    spec = data.get("observation_spec") or {}
    return _TemplateProfile(
        key=name,
        template_id=str(data.get("template_id", "")),
        title=str(practical.get("title", "")),
        apparatus=apparatus,
        text_tokens=frozenset(tokens),
        is_static=spec.get("verification_mode") == "static_fit",
        is_oscillation=bool(tokens & _OSCILLATION_TOKENS),
        has_timing=bool(tokens & _TIMING_TOKENS),
    )


def _load_profiles(
    templates: Optional[list] = None,
) -> list[_TemplateProfile]:
    """The registered templates as profiles. ``templates`` lets
    tests (and future template sets) supply raw template data
    dicts directly; each must carry its registry ``name`` under
    the ``_name`` key or be a ``(name, data)`` pair. With no
    argument the live registry is used."""
    if templates is not None:
        profiles = []
        for entry in templates:
            if isinstance(entry, tuple):
                name, data = entry
            elif isinstance(entry, dict):
                name, data = str(entry.get("_name", "")), entry
            else:
                continue
            if name and isinstance(data, dict):
                profiles.append(_profile_from_data(name, data))
        return profiles
    from .templates import list_templates, load_template_data

    profiles = []
    for entry in list_templates():
        try:
            data = load_template_data(entry["name"])
        except Exception:
            continue
        profiles.append(_profile_from_data(entry["name"], data))
    return profiles


# -------------------------------------------------------------- evidence


@dataclass
class IdentificationEvidence:
    """The evidence for one video, in the three signal kinds.

    ``transcript_text`` is the narration as transcribed (empty
    when the video has no readable speech). ``worker_apparatus``
    is the apparatus the ``/ai/analyse-video`` station named,
    when it was asked. ``motion`` is "periodic" (a genuine period
    was recovered), "static" (a track exists but no period), or
    "none" (no track). ``period_s`` is the recovered period, when
    one exists.
    """

    transcript_text: str = ""
    worker_apparatus: tuple[str, ...] = ()
    worker_sequence: str = ""
    motion: str = "none"
    period_s: Optional[float] = None

    @classmethod
    def from_transcript(cls, transcript) -> "IdentificationEvidence":
        """Evidence from a transcript alone (the import path's
        local evidence): the narration text, no Worker apparatus,
        no motion yet."""
        text = ""
        if transcript is not None:
            full_text = getattr(transcript, "full_text", None)
            if callable(full_text):
                text = str(full_text() or "")
            elif isinstance(full_text, str):
                text = full_text
            elif isinstance(transcript, str):
                text = transcript
        return cls(transcript_text=text)


def motion_from_track(
    track=None, periodic=None, *, static_evidence=False
) -> str:
    """The motion signature for the import path's own figures:
    "periodic" when a period was recovered; "static" ONLY when
    a track exists AND there is positive static evidence for
    it -- the caller passes ``static_evidence=True`` when the
    track passed identity (the thing followed is the expected
    object, holding still enough to read) or the
    frame-difference signature measured a readable,
    non-periodic scene; "none" otherwise. A track with no
    period and no such evidence is NO evidence either way, not
    a gift of 0.6 to every static template: "static" used to be
    returned for any track at all, which let a junk track
    (or a track of a diagram) favour every static-readings
    template at once."""
    if periodic is not None:
        return "periodic"
    if track is not None and static_evidence:
        return "static"
    return "none"


# --------------------------------------------------------------- scoring


@dataclass
class TemplateScore:
    """One template's three signal scores and its combination.

    ``distinctive_matched`` is the matched apparatus carried by
    this template ALONE (document frequency 1 across the
    registry) -- the grounding the proposal rule requires: a
    template with nothing distinctive matched is never proposed,
    however high its combined score. ``is_static`` is whether
    the template is a static-readings practical (its
    verification mode is a static fit): the measured-quantity
    veto removes static templates from consideration when the
    evidence times oscillations and names no extension or load
    measurement.
    """

    key: str
    template_id: str
    title: str
    apparatus: float = 0.0
    transcript: float = 0.0
    motion: float = 0.0
    combined: float = 0.0
    matched_apparatus: tuple[str, ...] = ()
    transcript_matched_apparatus: tuple[str, ...] = ()
    distinctive_matched: tuple[str, ...] = ()
    is_static: bool = False

    def to_dict(self) -> dict:
        return {
            "template_key": self.key,
            "template_id": self.template_id,
            "title": self.title,
            "apparatus": round(self.apparatus, 3),
            "transcript": round(self.transcript, 3),
            "motion": round(self.motion, 3),
            "combined": round(self.combined, 3),
            "matched_apparatus": list(self.matched_apparatus),
            "transcript_matched_apparatus": list(
                self.transcript_matched_apparatus
            ),
            "distinctive_matched": list(self.distinctive_matched),
            "is_static": bool(self.is_static),
        }


def _same_apparatus(a: str, b: str) -> bool:
    """True when two apparatus names are the SAME bench thing,
    for document frequency only. The relation is deliberately
    narrower than :func:`_names_match` (which asks whether an
    evidence name names an item, and is symmetric by design):
    a bare "balance" is a different instrument from a "spring
    balance", so the electrolysis template's "balance" must not
    steal the density template's "spring balance"
    distinctiveness -- while "slotted mass" IS the "slotted
    masses with hanger" and "thread" IS the "thread loops",
    the same thing described with more or less detail. Two
    names are the same apparatus when, after aliasing, they
    are equal; when one is a leading run of the other's words
    ("thread" in "thread loops", "retort stand" in "retort
    stand with clamp"); when one names the other in
    parentheses ("electrolytic cell (beaker)" IS a beaker); or
    when they share more than half of the LONGER name's words.
    A trailing "with ..." adjunct is accessory detail, not
    what the thing is, so it is stripped before comparing
    ("slotted masses with hanger" is slotted masses). A
    distinguishing modifier is NOT stripped: "spring" in
    "spring balance" is what the instrument is, and sharing
    only the generic head word ("balance", "mass", "spring")
    is half or less of the longer name, so it never counts."""
    a_words = _ordered_words(_aliased_name(a))
    b_words = _ordered_words(_aliased_name(b))
    if not a_words or not b_words:
        return False
    a_words = _strip_with_adjunct(a_words)
    b_words = _strip_with_adjunct(b_words)
    if a_words == b_words:
        return True
    if a_words == b_words[: len(a_words)]:
        return True
    if b_words == a_words[: len(b_words)]:
        return True
    if _in_parentheses(a, b) or _in_parentheses(b, a):
        return True
    a_tokens = set(a_words)
    b_tokens = set(b_words)
    overlap = a_tokens & b_tokens
    longer = max(len(a_tokens), len(b_tokens))
    return bool(overlap) and len(overlap) / longer > 0.5


def _strip_with_adjunct(words: list[str]) -> list[str]:
    """``words`` up to a trailing "with ..." adjunct: "slotted
    masses with hanger" is slotted masses; the hanger is
    accessory detail, not the apparatus itself."""
    if "with" in words:
        return words[: words.index("with")]
    return words


def _in_parentheses(name: str, other: str) -> bool:
    """True when ``name`` appears in parentheses inside
    ``other`` -- the template's own alias for the thing
    ("electrolytic cell (beaker)" is a beaker). Checked on
    the raw text: the normalised form strips parentheses."""
    if not name or not other:
        return False
    return f"({name.strip().lower()})" in other.lower()


def _df(
    item_name: str, profiles: list[_TemplateProfile]
) -> int:
    """Document frequency of an apparatus item across the
    registry: how many templates carry THIS apparatus. A
    template carries the item only when one of its (durable,
    identification) apparatus items is the same apparatus by
    :func:`_same_apparatus` -- never merely because the names
    share a token. A spring balance is not a spiral spring,
    so neither steals the other's distinctiveness by sharing
    the word "spring"; a slotted mass IS the slotted masses
    with hanger, and thread IS the thread loops, so those are
    shared apparatus with df above 1; and a bare balance is
    not a spring balance, so the electrolysis template's
    "balance" does not steal the density template's "spring
    balance" distinctiveness either. An item carried by one
    template alone has df 1 -- it is distinctive, the one
    thing that names its practical; an item every template
    carries has df equal to the registry size and
    discriminates nothing. The count is 0 when no template
    carries the item -- a phantom "1" used to award an
    apparatus match to a template whose apparatus the evidence
    never named. An item with no tokens at all is not carried
    by any template and also scores 0."""
    if not _tokens(item_name):
        return 0
    found = 0
    for profile in profiles:
        for other in profile.apparatus:
            if _same_apparatus(item_name, other):
                found += 1
                break
    return found


def _transcript_is_degenerate(text: str) -> bool:
    """True when the transcription is a loop, not speech: the
    same word four times running, or the same two-word phrase
    three times running (a transcriber looping on a hum or a
    repeated sound). Counting runs (1, 2, 3...) are distinct
    words and never trip this, and neither does ordinary
    emphatic repetition below the thresholds. A degenerate
    transcript is unreliable evidence: the scorer halves its
    transcript score and names it, instead of letting a
    looped word saturate the topic match."""
    words = [
        word for word in _TOKEN.findall((text or "").lower())
    ]
    if len(words) < 4:
        return False
    run = 1
    for prev, current in zip(words, words[1:]):
        run = run + 1 if current == prev else 1
        if run >= 4:
            return True
    for start in range(len(words) - 5):
        pair = words[start : start + 2]
        if (
            words[start + 2 : start + 4] == pair
            and words[start + 4 : start + 6] == pair
        ):
            return True
    return False


def _measured_quantity_veto(
    evidence: IdentificationEvidence,
) -> tuple[bool, str]:
    """The measured-quantity veto (F1): True when the evidence
    says the video TIMES OSCILLATIONS and names no
    extension/load measurement -- so no static-readings
    template may be proposed for it. Oscillation evidence is
    a recovered period, a counting run in the narration, or
    oscillation words in the narration or the Worker's
    procedure summary; extension evidence is any extension /
    load / stretch word in the same texts. Genuine Hooke
    evidence names the extension, so it is never vetoed; a
    video that only times swings, with a spring in shot, is
    timing something -- not reading extensions -- and the
    apparatus-sharing pair (Hooke's law vs spring
    oscillation) must not be decided by apparatus alone.
    Returns (vetoed, plain-words line)."""
    words = _word_tokens(evidence.transcript_text)
    words |= _word_tokens(evidence.worker_sequence)
    oscillation = (
        evidence.motion == "periodic"
        or _counting_run(evidence.transcript_text) is not None
        or bool(words & _OSCILLATION_TOKENS)
    )
    extension = bool(words & _EXTENSION_TOKENS)
    if oscillation and not extension:
        return True, (
            "The video times oscillations -- it counts or times "
            "swings, or a period was recovered -- and names no "
            "extension or load measurement, so no static-readings "
            "template was considered for it."
        )
    return False, ""


def score_templates(
    evidence: IdentificationEvidence,
    templates: Optional[list] = None,
) -> list[TemplateScore]:
    """Score every registered template against the evidence.

    Apparatus: inverse-document-frequency over the registry --
    an item shared by every template is worth nothing as a
    discriminator; an item one template alone carries is worth
    the most. Worker-named apparatus counts in full; apparatus
    the narration itself names counts half. Transcript:
    IDF-weighted recall of the evidence's words (narration plus
    the Worker's procedure summary) against the template's own
    words, scaled so covering 0.60 of the evidence's
    distinctive words is a full match, plus the counting bonus
    for timing templates; a degenerate (looped) transcription
    halves the score. Motion: a genuine period favours
    oscillation templates; a static track favours static-readings
    templates; no track is no evidence.
    """
    profiles = _load_profiles(templates)
    if not profiles:
        return []
    count = len(profiles)

    def _idf(item_name: str) -> float:
        return 1.0 - _df(item_name, profiles) / count

    transcript_tokens = _word_tokens(evidence.transcript_text)
    counting = _counting_run(evidence.transcript_text)
    worker_names = [str(name) for name in evidence.worker_apparatus]
    worker_text_tokens = _word_tokens(" ".join(worker_names))
    worker_text_tokens |= _word_tokens(evidence.worker_sequence)
    # The transcript evidence is the narration PLUS the Worker's
    # procedure summary (narration about the video too), as one
    # word set. Each word is weighted by inverse document
    # frequency over the registry -- see the recall below. A
    # word NO template uses (notebook, calculator, "person")
    # carries no discriminating information at all, so it is
    # left out of the recall entirely: counting it at full
    # weight would punish every template alike for the evidence
    # mentioning things outside the library, which is noise,
    # not discrimination.
    evidence_words = transcript_tokens | worker_text_tokens
    token_weights = {}
    for token in evidence_words:
        carried = sum(
            1 for p in profiles if token in p.text_tokens
        )
        if carried >= 1:
            token_weights[token] = 1.0 - carried / count
    evidence_weight = sum(token_weights.values())
    degenerate = _transcript_is_degenerate(evidence.transcript_text)

    scores: list[TemplateScore] = []
    for profile in profiles:
        # --- apparatus: distinctive items evidenced, weighted
        total_weight = 0.0
        matched_weight = 0.0
        matched: list[str] = []
        distinctive_matched: list[str] = []
        transcript_matched: list[str] = []
        for item in profile.apparatus:
            weight = _idf(item)
            total_weight += weight
            worker_hit = any(
                _names_match(item, name) for name in worker_names
            )
            if worker_hit:
                matched_weight += weight
                matched.append(item)
                if _df(item, profiles) == 1:
                    distinctive_matched.append(item)
                continue
            # Spoken apparatus: an item whose DISTINCTIVE token
            # (a token no other template's apparatus carries)
            # appears in the narration, or whose full name is
            # spoken. Generic shared words ("rule", "mass") never
            # count on their own -- they cannot tell templates
            # apart.
            item_tokens = _tokens(item)
            distinctive = {
                token
                for token in item_tokens
                if _df_token(token, profiles, profile) == 1
            }
            spoken = bool(distinctive & transcript_tokens) or (
                _normalised(item) in _normalised(evidence.transcript_text)
                and item_tokens
            )
            if spoken:
                matched_weight += 0.5 * weight
                matched.append(item)
                transcript_matched.append(item)
                if _df(item, profiles) == 1:
                    distinctive_matched.append(item)
        apparatus_score = (
            matched_weight / total_weight if total_weight > 0 else 0.0
        )

        # --- transcript: IDF-weighted recall of the evidence's
        #     words against the template's own words, scaled, plus
        #     the counting bonus for timing templates. Pure numbers
        #     are left out of the overlap: a counted "16" or "20"
        #     in the narration would otherwise match any template
        #     that happens to list those values (16 cm, 20
        #     oscillations) -- coincidence, not topic. Numbers are
        #     judged separately, by the counting run.
        #     Recall, not Jaccard: the fraction of the EVIDENCE's
        #     distinctive words the template covers. A plain
        #     Jaccard saturated near 0.70-0.75 for EVERY template
        #     on generic lab narration, because its union is
        #     dominated by words every template shares (mass,
        #     measure, rule) -- the true template could not be
        #     told from the rest. Weighted by inverse document
        #     frequency, a shared word counts for almost nothing
        #     and a word one template alone uses (upthrust,
        #     Archimedes) counts in full, so the true template
        #     covers 0.59-0.96 of the evidence's distinctive
        #     words while the rest cover far less. The scale
        #     (0.60) makes covering that much a full match: real
        #     teacher speech is informal, and even the true
        #     template covers only ~0.59 of the density video's
        #     distinctive words. A degenerate (looped)
        #     transcription halves the score: its words are
        #     unreliable evidence, not a topic match.
        profile_words = set(profile.text_tokens)
        covered = sum(
            weight
            for token, weight in token_weights.items()
            if token in profile_words
        )
        recall = (
            covered / evidence_weight if evidence_weight > 0 else 0.0
        )
        transcript_score = min(1.0, recall / _TRANSCRIPT_RECALL_SCALE)
        if counting is not None and profile.has_timing:
            transcript_score = min(1.0, transcript_score + 0.5)
        if degenerate:
            transcript_score *= _DEGENERATE_TRANSCRIPT_FACTOR

        # --- motion: the perception signature
        if evidence.motion == "periodic":
            motion_score = 1.0 if profile.is_oscillation else 0.0
        elif evidence.motion == "static":
            if profile.is_static:
                motion_score = 0.6
            elif profile.is_oscillation:
                motion_score = 0.2
            else:
                motion_score = 0.4
        else:
            motion_score = 0.0

        combined = (
            APPARATUS_WEIGHT * apparatus_score
            + TRANSCRIPT_WEIGHT * transcript_score
            + MOTION_WEIGHT * motion_score
        )
        scores.append(
            TemplateScore(
                key=profile.key,
                template_id=profile.template_id,
                title=profile.title,
                apparatus=round(min(1.0, max(0.0, apparatus_score)), 3),
                transcript=round(min(1.0, max(0.0, transcript_score)), 3),
                motion=round(min(1.0, max(0.0, motion_score)), 3),
                combined=round(min(1.0, max(0.0, combined)), 3),
                matched_apparatus=tuple(matched),
                transcript_matched_apparatus=tuple(transcript_matched),
                distinctive_matched=tuple(distinctive_matched),
                is_static=profile.is_static,
            )
        )
    scores.sort(key=lambda score: (-score.combined, score.key))
    return scores


def _df_token(
    token: str,
    profiles: list[_TemplateProfile],
    own: _TemplateProfile,
) -> int:
    """How many templates carry ``token`` in their apparatus."""
    found = 0
    for profile in profiles:
        for item in profile.apparatus:
            if token in _tokens(item):
                found += 1
                break
    return max(1, found)


# -------------------------------------------------------------- proposal


@dataclass
class IdentificationProposal:
    """The scored proposal for one video: a template, or a plain
    "cannot tell".

    ``template_key`` is the registry name (e.g. "hooke") or None.
    ``confidence`` is the winning combined score; ``band`` is
    HIGH / MEDIUM / LOW (None when there is no proposal).
    ``evidence_list`` is the plain-words evidence behind the
    decision. ``worker_status`` records what the Worker did:
    "ok", "not_set_up", "unavailable", "invalid_response", or
    "not_asked" (the local path, which sends nothing).
    ``video_contributed_measurement`` is False unless the caller
    knows the video supplied measured rows: the blueprint says in
    plain words when the video contributed no measurement.
    ``worker_apparatus`` is the apparatus the station named, when
    it was asked -- kept structured in the record so a later run
    can re-score the same evidence offline. ``worker_sequence``
    is the station's procedure summary, kept for the same reason:
    the transcript score reads its words too.
    ``worker_analysis`` is the Worker's raw analysis dict for
    THIS run only (runtime-only: never serialised, so it is not
    in ``to_dict`` / ``from_dict``) -- the UI keeps it for the
    generated path and for the unreadable-detail message.
    """

    template_key: Optional[str] = None
    template_id: str = ""
    title: str = ""
    confidence: float = 0.0
    band: Optional[str] = None
    status: str = "cannot_tell"  # "proposed" | "cannot_tell"
    reason: str = ""
    evidence_list: list[str] = field(default_factory=list)
    scores: list[TemplateScore] = field(default_factory=list)
    worker_status: str = "not_asked"
    worker_apparatus: tuple[str, ...] = ()
    worker_sequence: str = ""
    video_contributed_measurement: bool = False
    worker_analysis: Optional[dict] = None
    #: Logical analyse attempts made (the full retry budget is
    #: MAX_WORKER_ATTEMPTS before the station is given up on).
    worker_attempts: int = 0

    def to_dict(self) -> dict:
        return {
            "template_key": self.template_key,
            "template_id": self.template_id,
            "title": self.title,
            "confidence": round(float(self.confidence), 3),
            "band": self.band,
            "status": self.status,
            "reason": self.reason,
            "evidence": list(self.evidence_list),
            "scores": [score.to_dict() for score in self.scores],
            "worker_status": self.worker_status,
            "worker_apparatus": list(self.worker_apparatus),
            "worker_sequence": self.worker_sequence,
            "video_contributed_measurement": bool(
                self.video_contributed_measurement
            ),
            "worker_attempts": int(self.worker_attempts or 0),
        }

    @classmethod
    def from_dict(cls, data) -> "IdentificationProposal":
        if not isinstance(data, dict):
            return cls(reason="no identification was recorded")
        scores = []
        for raw in data.get("scores") or []:
            if not isinstance(raw, dict):
                continue
            scores.append(
                TemplateScore(
                    key=str(raw.get("template_key", "")),
                    template_id=str(raw.get("template_id", "")),
                    title=str(raw.get("title", "")),
                    apparatus=float(raw.get("apparatus", 0.0)),
                    transcript=float(raw.get("transcript", 0.0)),
                    motion=float(raw.get("motion", 0.0)),
                    combined=float(raw.get("combined", 0.0)),
                    matched_apparatus=tuple(
                        raw.get("matched_apparatus") or []
                    ),
                    transcript_matched_apparatus=tuple(
                        raw.get("transcript_matched_apparatus") or []
                    ),
                    distinctive_matched=tuple(
                        raw.get("distinctive_matched") or []
                    ),
                    is_static=bool(raw.get("is_static", False)),
                )
            )
        return cls(
            template_key=data.get("template_key"),
            template_id=str(data.get("template_id", "")),
            title=str(data.get("title", "")),
            confidence=float(data.get("confidence", 0.0) or 0.0),
            band=data.get("band"),
            status=str(data.get("status", "cannot_tell")),
            reason=str(data.get("reason", "")),
            evidence_list=list(data.get("evidence") or []),
            scores=scores,
            worker_status=str(data.get("worker_status", "not_asked")),
            worker_apparatus=tuple(data.get("worker_apparatus") or []),
            worker_sequence=str(data.get("worker_sequence", "") or ""),
            video_contributed_measurement=bool(
                data.get("video_contributed_measurement", False)
            ),
            worker_attempts=int(data.get("worker_attempts") or 0)
            if isinstance(data.get("worker_attempts"), (int, float))
            and not isinstance(data.get("worker_attempts"), bool)
            else 0,
        )

    def plain(self) -> str:
        """The one-line status, in the checker's plain style."""
        if self.status == "proposed" and self.template_key:
            band = f" — {self.band} CONFIDENCE" if self.band else ""
            return (
                "IDENTIFICATION — THIS VIDEO LOOKS LIKE "
                f"{self.title.upper()} (CONFIDENCE "
                f"{self.confidence:.2f}{band}); THE TEMPLATE WAS NOT "
                "CHANGED — TEACHER TO CONFIRM"
            )
        return (
            "IDENTIFICATION — THE VIDEO COULD NOT BE MATCHED TO A "
            "PRACTICAL — NO TEMPLATE WAS PROPOSED"
        )


def _band_for(confidence: float) -> Optional[str]:
    for bound, label in CONFIDENCE_BANDS:
        if confidence >= bound:
            return label
    return None


def _evidence_lines(
    evidence: IdentificationEvidence, scores: list[TemplateScore]
) -> list[str]:
    """The plain-words evidence behind a decision, in the order
    the signals were weighed."""
    lines: list[str] = []
    if evidence.worker_apparatus:
        lines.append(
            "The video analysis named the apparatus: "
            + "; ".join(str(name) for name in evidence.worker_apparatus)
            + "."
        )
    else:
        lines.append(
            "No video analysis named the apparatus "
            "(the Worker was not asked, or named none)."
        )
    spoken = []
    for score in scores:
        spoken.extend(score.transcript_matched_apparatus)
    if spoken:
        lines.append(
            "The narration names this apparatus: "
            + "; ".join(sorted(set(spoken)))
            + "."
        )
    else:
        lines.append("The narration names no apparatus.")
    counting = _counting_run(evidence.transcript_text)
    if counting is not None:
        lines.append(
            f"The narration counts {counting[0]} to {counting[1]} "
            "-- timing language."
        )
    if _transcript_is_degenerate(evidence.transcript_text):
        lines.append(
            "The transcription repeats the same word or phrase "
            "over and over -- a looped transcription, so its "
            "words count for half their usual weight."
        )
    if evidence.motion == "periodic":
        period = (
            f" (period {evidence.period_s:.2f} s)"
            if evidence.period_s
            else ""
        )
        lines.append(
            "The tracked motion is periodic" + period + "."
        )
    elif evidence.motion == "static":
        lines.append(
            "No period was found in the tracked motion -- the "
            "motion is consistent with a static readings practical."
        )
    else:
        lines.append("No motion track was available to judge.")
    return lines


def propose_template(
    evidence: Optional[IdentificationEvidence] = None,
    *,
    transcript=None,
    motion: str = "none",
    period_s: Optional[float] = None,
    worker_apparatus: tuple[str, ...] = (),
    worker_sequence: str = "",
    templates: Optional[list] = None,
    candidate: Optional[str] = None,
) -> IdentificationProposal:
    """Score the video's evidence and propose a template -- or
    say plainly it cannot be told.

    ``evidence`` (or the keyword pieces it is built from) is the
    local evidence: the transcript, the motion signature, and any
    apparatus already named. ``candidate`` is a template the
    teacher (or the import path) already has in mind: the proposal
    is only ever returned for the candidate when the evidence
    supports it -- when the evidence points elsewhere, or at
    nothing, the answer is "cannot tell" naming the candidate as
    unsupported. A candidate is NEVER forced onto the video.

    This function sends nothing anywhere: it scores evidence
    already on this computer.
    """
    if evidence is None:
        base = IdentificationEvidence.from_transcript(transcript)
        evidence = IdentificationEvidence(
            transcript_text=base.transcript_text,
            worker_apparatus=tuple(worker_apparatus),
            worker_sequence=worker_sequence,
            motion=motion,
            period_s=period_s,
        )
    scores = score_templates(evidence, templates)
    evidence_list = _evidence_lines(evidence, scores)
    if not scores:
        return IdentificationProposal(
            status="cannot_tell",
            reason="No practical template is registered to match against.",
            evidence_list=evidence_list,
        )
    # The measured-quantity veto (F1): when the evidence times
    # oscillations and names no extension/load measurement, no
    # static-readings template is considered at all -- the five
    # bars below are then applied to the remaining templates
    # only. The veto is additive: it removes candidates, it
    # never proposes one, and a template that passes every bar
    # on its own merits can still be proposed. The veto line
    # joins the evidence so the "cannot tell" says why the
    # static templates were not considered.
    vetoed, veto_line = _measured_quantity_veto(evidence)
    if vetoed:
        evidence_list = list(evidence_list) + [veto_line]
    considered = (
        [score for score in scores if not score.is_static]
        if vetoed
        else scores
    )
    if not considered:
        return IdentificationProposal(
            status="cannot_tell",
            reason=(
                "The video could not be matched to a practical: "
                + veto_line
                + " No non-static template is registered to "
                "consider instead."
            ),
            evidence_list=evidence_list,
            scores=scores,
        )
    top = considered[0]
    runner_up = considered[1] if len(considered) > 1 else None
    margin = (
        top.combined - runner_up.combined if runner_up is not None else 1.0
    )

    candidate_title = None
    if candidate is not None:
        for score in scores:
            if score.key == candidate:
                candidate_title = score.title
                break
        if candidate_title is None:
            return IdentificationProposal(
                status="cannot_tell",
                reason=(
                    f"'{candidate}' is not a registered practical "
                    "template, so it cannot be proposed for this video."
                ),
                evidence_list=evidence_list,
                scores=scores,
            )

    passes = (
        top.combined >= PROPOSE_MIN_CONFIDENCE
        and margin >= PROPOSE_MIN_MARGIN
        and top.apparatus >= PROPOSE_MIN_APPARATUS
        and len(top.distinctive_matched) >= 1
    )
    if not passes:
        reasons = []
        if vetoed:
            reasons.append(
                "the video times oscillations and names no "
                "extension or load measurement, so no "
                "static-readings template was considered"
            )
        if top.combined < PROPOSE_MIN_CONFIDENCE:
            reasons.append(
                f"the best match ({top.title}) scored "
                f"{top.combined:.3f}, below the "
                f"{PROPOSE_MIN_CONFIDENCE:.3f} needed to claim a "
                "match -- the evidence is not strong enough to "
                "say which practical this is"
            )
        if margin < PROPOSE_MIN_MARGIN:
            reasons.append(
                f"the lead over the next match is only {margin:.3f}, "
                f"below the {PROPOSE_MIN_MARGIN:.3f} margin"
            )
        if top.apparatus < PROPOSE_MIN_APPARATUS:
            reasons.append(
                f"the best match's apparatus score is only "
                f"{top.apparatus:.3f} -- no apparatus was identified "
                "clearly enough to tell the practicals apart"
            )
        if not top.distinctive_matched and top.matched_apparatus:
            shared = top.matched_apparatus
            if len(shared) == 1:
                items_text, verb = shared[0], "is"
            else:
                items_text = (
                    ", ".join(shared[:-1]) + " and " + shared[-1]
                )
                verb = "are"
            reasons.append(
                f"nothing in the video names the apparatus that "
                f"only {top.title} uses -- {items_text} {verb} "
                "used in several practicals, so they cannot tell "
                "them apart"
            )
        reason = (
            "The video could not be matched to a practical: "
            + "; ".join(reasons)
            + "."
        )
        if candidate_title is not None:
            reason += (
                f" In particular, the evidence does not support "
                f"{candidate_title}."
            )
        return IdentificationProposal(
            status="cannot_tell",
            reason=reason,
            evidence_list=evidence_list,
            scores=scores,
        )

    if candidate is not None and top.key != candidate:
        return IdentificationProposal(
            status="cannot_tell",
            reason=(
                f"The evidence points to {top.title} (confidence "
                f"{top.combined:.3f}), not {candidate_title} -- no "
                "template was forced onto the video."
            ),
            evidence_list=evidence_list,
            scores=scores,
        )

    proposal = IdentificationProposal(
        template_key=top.key,
        template_id=top.template_id,
        title=top.title,
        confidence=top.combined,
        band=_band_for(top.combined),
        status="proposed",
        reason=(
            f"{top.title} leads the next match by {margin:.3f} "
            f"at confidence {top.combined:.3f}."
        ),
        evidence_list=evidence_list,
        scores=scores,
    )
    if candidate is not None:
        proposal.evidence_list = evidence_list + [
            "The proposal agrees with the teacher's chosen template."
        ]
    return proposal


# ------------------------------------------------------- worker refinement


def build_analyse_client(
    opener=None, token_provider=None
):
    """An ``AnalyseVideoClient`` over the configured Worker
    address, or None when no endpoint is configured -- exactly
    the assisted-analysis configuration rule. ``token_provider``
    is passed through untouched: the client calls it fresh per
    request, and no token value is ever stored or logged here."""
    from .muse_stations import AnalyseVideoClient, worker_url_from_env

    url = worker_url_from_env()
    if not url:
        return None
    return AnalyseVideoClient(url, opener=opener, token_provider=token_provider)


def _hints_for(templates: Optional[list] = None) -> str:
    """The neutral hints line for the Worker's hints field:
    name only the apparatus you can see; do not guess which
    practical it is. The OLD hints named every library
    template's title ("The practical is one of these, or none
    of them: ..."), which told the station the answer before
    it had looked -- a station that guesses the practical from
    a named list cannot be trusted to have SEEN it. The
    library titles are never sent now; the station's apparatus
    names and procedure summary are scored against the
    templates locally, where the bars apply. ``templates`` is
    accepted (and ignored) so existing callers keep working.
    """
    return (
        "Name only the apparatus you can see; do not guess "
        "which practical it is."
    )


def _analysis_as_dict(analysis) -> Optional[dict]:
    """A Worker's analysis as a plain dict for the runtime-only
    ``worker_analysis`` field, or None when it cannot be
    represented that way."""
    if isinstance(analysis, dict):
        return analysis
    to_dict = getattr(analysis, "to_dict", None)
    if callable(to_dict):
        try:
            value = to_dict()
        except Exception:
            value = None
        if isinstance(value, dict):
            return value
    try:
        from dataclasses import asdict, is_dataclass

        if is_dataclass(analysis):
            return asdict(analysis)
    except Exception:
        return None
    return None


def refine_with_worker(
    evidence: IdentificationEvidence,
    *,
    sampled_frames=None,
    duration_s: Optional[float] = None,
    video_path=None,
    stations_service=None,
    analyse_client=None,
    templates: Optional[list] = None,
    candidate: Optional[str] = None,
) -> IdentificationProposal:
    """Re-score a local proposal with the Muse station's reading
    of the sampled frames.

    The local proposal is scored first and stands on its own when
    the Worker is not configured (``not_set_up``), cannot be
    reached (``unavailable``), or answers unusably
    (``invalid_response``) -- in every one of those cases the
    returned proposal is the local one, with ``worker_status``
    saying so. A usable Worker reply merges its apparatus names
    (and procedure summary) into the evidence and the proposal is
    re-scored; the Worker refines, it never overrides a local
    refusal by itself -- the same proposal bar applies to the
    refined scores. Never raises.

    ``video_path`` lets the station sample the frames itself
    (the live UI path passes the path, not pre-sampled frames).
    The full retry budget is used before the station is given
    up on (Prince, 2026-12-12: every video gets an answer): a
    retryable status -- ``unavailable``, ``invalid_response``
    or ``no_frames``, or an attempt that raised -- is retried
    up to :data:`~mimforge.assisted_analysis.MAX_WORKER_ATTEMPTS`
    logical attempts, each of which already retries transport
    failures inside the station. A decided status
    (``not_set_up``, ``off``, ``unreadable``) is answered
    as-is: retrying it cannot change the answer. The attempt
    count is named in the evidence when a retry happened.
    """
    local = propose_template(
        evidence, templates=templates, candidate=candidate
    )
    client = analyse_client
    service = stations_service
    if service is None and client is None:
        local.worker_status = "not_set_up"
        local.evidence_list = list(local.evidence_list) + [
            "The Worker is not set up -- the local proposal stands."
        ]
        return local
    from .assisted_analysis import MAX_WORKER_ATTEMPTS

    hints = _hints_for(templates)
    result = None
    attempts = 0
    while attempts < MAX_WORKER_ATTEMPTS:
        attempts += 1
        try:
            if service is not None:
                result = service.analyse_video(
                    video_path=video_path,
                    sampled_frames=sampled_frames,
                    duration_s=duration_s,
                    hints=hints,
                )
            else:
                frames = list(sampled_frames or [])
                if not frames or duration_s is None:
                    local.worker_status = "not_set_up"
                    local.evidence_list = list(local.evidence_list) + [
                        "No frames were supplied for the video analysis "
                        "-- the local proposal stands."
                    ]
                    return local
                result = client.analyse(
                    frames, float(duration_s), hints=hints
                )
        except Exception:
            result = None
        status = getattr(result, "status", "unavailable")
        if (
            status in ("unavailable", "invalid_response", "no_frames")
            and attempts < MAX_WORKER_ATTEMPTS
        ):
            continue
        break

    status = getattr(result, "status", "unavailable")
    retry_line = (
        f" The video analysis was tried {attempts} times."
        if attempts > 1
        else ""
    )
    if status != "ok" or getattr(result, "analysis", None) is None:
        local.worker_status = status if isinstance(status, str) else "unavailable"
        local.worker_attempts = attempts
        # The analysis is kept even on a failed status when the
        # station sent one: an "unreadable" reply carries the
        # cleared analysis with its readability reasons, and the
        # UI shows those reasons instead of a bare status.
        if getattr(result, "analysis", None) is not None:
            local.worker_analysis = _analysis_as_dict(result.analysis)
        local.evidence_list = list(local.evidence_list) + [
            f"The video analysis answered '{local.worker_status}' -- "
            "the local proposal stands." + retry_line
        ]
        return local

    analysis = result.analysis
    names = []
    for item in getattr(analysis, "apparatus", ()):  # validated names
        name = getattr(item, "name", "")
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    refined_evidence = IdentificationEvidence(
        transcript_text=evidence.transcript_text,
        worker_apparatus=tuple(names),
        worker_sequence=getattr(analysis, "sequence", "") or "",
        motion=evidence.motion,
        period_s=evidence.period_s,
    )
    refined = propose_template(
        refined_evidence, templates=templates, candidate=candidate
    )
    refined.worker_status = "ok"
    refined.worker_attempts = attempts
    refined.worker_apparatus = tuple(names)
    refined.worker_sequence = getattr(analysis, "sequence", "") or ""
    refined.worker_analysis = _analysis_as_dict(analysis)
    refined.evidence_list = list(refined.evidence_list) + [
        "Refined by the video analysis of the sampled frames."
        + retry_line
    ]
    return refined


def identify_video(
    video_path,
    *,
    transcript=None,
    motion: str = "none",
    period_s: Optional[float] = None,
    stations_service=None,
    analyse_client=None,
    token_provider=None,
    templates: Optional[list] = None,
    candidate: Optional[str] = None,
    sample_interval_s: float = 1.0,
) -> IdentificationProposal:
    """Identify the practical in one video: the local proposal,
    refined by the Worker when one is configured.

    Frames are sampled locally (the assisted-analysis sampler)
    and sent to the ``/ai/analyse-video`` station ONLY when a
    client is supplied or the Worker is configured -- this is the
    explicit entry point a teacher action (a future "IDENTIFY
    THIS VIDEO" button) calls; nothing in the import path calls
    it on its own. With no Worker configured the answer is the
    local proposal with ``worker_status`` "not_set_up": the video
    is not sent anywhere. Never raises: an unreadable video is
    "cannot tell" with the reason in plain words.
    """
    from .perception import probe_video

    try:
        info = probe_video(video_path)
        duration = float(info.duration_s)
    except Exception as exc:
        return IdentificationProposal(
            status="cannot_tell",
            reason=f"The video could not be read: {exc}",
            worker_status="not_set_up",
        )
    base = IdentificationEvidence.from_transcript(transcript)
    evidence = IdentificationEvidence(
        transcript_text=base.transcript_text,
        motion=motion,
        period_s=period_s,
    )
    client = analyse_client
    service = stations_service
    if service is None and client is None:
        client = build_analyse_client(token_provider=token_provider)
    if service is None and client is None:
        local = propose_template(
            evidence, templates=templates, candidate=candidate
        )
        local.worker_status = "not_set_up"
        local.evidence_list = list(local.evidence_list) + [
            "The Worker is not set up -- the local proposal stands."
        ]
        return local
    try:
        from .assisted_analysis import sample_frames

        frames = sample_frames(
            video_path, interval_s=sample_interval_s
        )
    except Exception:
        local = propose_template(
            evidence, templates=templates, candidate=candidate
        )
        local.worker_status = "unavailable"
        local.evidence_list = list(local.evidence_list) + [
            "No frames could be sampled -- the local proposal stands."
        ]
        return local
    return refine_with_worker(
        evidence,
        sampled_frames=frames,
        duration_s=duration,
        stations_service=service,
        analyse_client=client,
        templates=templates,
        candidate=candidate,
    )


# ------------------------------------------------------------ plain words


def _coerced_proposal(proposal):
    """A proposal as an :class:`IdentificationProposal`, or None
    when the record is malformed: the template key must be a
    string or None, the confidence a number in 0..1, the status
    one of the two known values, the band one of the known
    labels. A malformed record renders nothing anywhere -- it
    must never break a draft or a blueprint."""
    if isinstance(proposal, IdentificationProposal):
        candidate = proposal
    elif isinstance(proposal, dict):
        try:
            candidate = IdentificationProposal.from_dict(proposal)
        except Exception:
            return None
    else:
        return None
    if candidate.template_key is not None and not isinstance(
        candidate.template_key, str
    ):
        return None
    if not isinstance(candidate.confidence, (int, float)) or isinstance(
        candidate.confidence, bool
    ):
        return None
    if not 0.0 <= float(candidate.confidence) <= 1.0:
        return None
    if candidate.status not in ("proposed", "cannot_tell"):
        return None
    if candidate.band not in (None, "HIGH", "MEDIUM", "LOW"):
        return None
    return candidate


def identification_warnings(proposal) -> list[str]:
    """The draft warnings for a proposal: the identification is
    recorded as a suggestion the teacher confirms, never as a
    decision. A "cannot tell" is recorded too -- the teacher must
    know no template was proposed."""
    if proposal is None:
        return []
    proposal = _coerced_proposal(proposal)
    if proposal is None:
        return []
    if proposal.status == "proposed" and proposal.template_key:
        band = f", {proposal.band} CONFIDENCE" if proposal.band else ""
        lines = [
            "IDENTIFICATION: this video looks like "
            f"{proposal.title} (confidence "
            f"{proposal.confidence:.2f}{band}) -- the template was "
            "NOT changed; teacher to confirm before use"
        ]
        if proposal.band == "LOW":
            lines.append(
                "IDENTIFICATION: the match is LOW CONFIDENCE -- "
                "confirm the practical from the apparatus in the "
                "video before trusting the draft"
            )
        return lines
    return [
        "IDENTIFICATION: the video could not be matched to a "
        "practical -- no template was proposed; teacher to choose"
    ]


def identification_lines(proposal) -> list[str]:
    """The plain-words lines for the blueprint's identification
    block: the proposed template and its confidence (low
    confidence labelled as such), the evidence, and -- unless the
    caller knows the video supplied measured rows -- the plain
    statement that the video contributed no measurement, so the
    worked values are never read as measurements from the video.
    """
    if proposal is None:
        return []
    proposal = _coerced_proposal(proposal)
    if proposal is None:
        return []
    lines: list[str] = []
    if proposal.status == "proposed" and proposal.template_key:
        band = f" — {proposal.band} CONFIDENCE" if proposal.band else ""
        lines.append(
            "Identification — this video looks like "
            f"{proposal.title} (confidence "
            f"{proposal.confidence:.2f}{band})."
        )
        if proposal.band == "LOW":
            lines.append(
                "Low confidence — the teacher must confirm the "
                "practical from the apparatus in the video before "
                "trusting this match."
            )
        lines.append(
            "The identification is a proposal only: it suggests "
            "the template, it never applies one."
        )
    else:
        lines.append(
            "Identification — the video could not be matched to a "
            "practical, so no template was proposed."
        )
        if proposal.reason:
            lines.append(proposal.reason)
    for line in proposal.evidence_list:
        lines.append(line)
    if not proposal.video_contributed_measurement:
        lines.append(NO_MEASUREMENT_LINE)
    return lines


# ------------------------------------------------------- cause and effect


#: Sources a cause -> effect pair can carry. "recovered" means
#: the effect was stated in the video evidence itself (the step
#: wording, the template's own expected observation, or a
#: recovered reading); "teacher_confirm" means it was inferred
#: from the action wording plus the apparatus alone -- a
#: standard consequence of that action, never a measurement;
#: "absent" means nothing was recovered and nothing was
#: inferred -- the effect is left blank for the teacher.
CAUSE_EFFECT_SOURCES = ("recovered", "teacher_confirm", "fitted", "absent")


@dataclass(frozen=True)
class CauseEffect:
    """One action's causal chain: what was done (cause) and the
    visible change it produced (effect).

    ``source`` is "recovered", "teacher_confirm" or "absent"
    (see :data:`CAUSE_EFFECT_SOURCES`). ``evidence`` names what
    the effect rests on: the wording clause, the reading, or
    the inference trigger. An absent effect has an empty
    ``effect`` -- it is never filled with a plausible change.
    """

    cause: str
    effect: str
    source: str
    evidence: str = ""

    def to_dict(self) -> dict:
        return {
            "cause": self.cause,
            "effect": self.effect,
            "source": self.source,
            "evidence": self.evidence,
        }


def _ce_clean(text: Any, max_chars: int = 160) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = " ".join(text.split()).strip(" .").strip()
    if not cleaned:
        return ""
    cleaned = cleaned[:max_chars].rstrip()
    return cleaned[0].upper() + cleaned[1:]


#: The generic teacher-confirm placeholder the generated
#: builder puts in a step's expected observation when nothing
#: was recovered. An expected observation carrying this text
#: states nothing about the step's effect, so it never counts
#: as a recovered effect.
_TEACHER_CONFIRM_PLACEHOLDER = "teacher to confirm"

#: Change clauses the step wording itself states, in the order
#: they are tried: the first match is the recovered effect.
#: Each entry is (pattern, extractor): the extractor is a group
#: index (0 = the whole match) or a callable taking the match
#: and returning the effect clause. The clause is the visible
#: change as worded -- the thing that changed and how -- never
#: a restatement of the action. Matching is on whole words.
#: "Strong" clauses name a structural change (a stretch, a
#: swing, a colour change, a table update); "weak" clauses only
#: state a displayed value, so a reading link is tried before
#: them -- the reading names the quantity the step measured.
_STRONG_EFFECT_CLAUSE_PATTERNS: tuple[tuple[re.Pattern, Any], ...] = (
    # The spring stretches / extends further when load is added.
    (
        re.compile(
            r"\b(?:the\s+)?(?:spring|wire|elastic)"
            r"\s+(?:stretches|extends?)(?:\s+further)?\b",
            re.IGNORECASE,
        ),
        0,
    ),
    # The results table updates to show a new value.
    (
        re.compile(
            r"\btable\s+updates?\s+to\s+show\s+[^.,;]+",
            re.IGNORECASE,
        ),
        0,
    ),
    # Bubbles form (electrolysis, boiling, dissolving gas).
    (
        re.compile(
            r"\bbubbles?\s+form(?:s|ed)?\s*(?:on\s+[^.,;]+)?",
            re.IGNORECASE,
        ),
        0,
    ),
    # Meters / displays return to zero when a contact opens.
    (
        re.compile(
            r"\b(?:meters?|displays?|needle|reading)"
            r"\s+(?:returns?|falls?|drops?)\s+to\s+zero\b",
            re.IGNORECASE,
        ),
        0,
    ),
    # A sharp image forms on the screen.
    (
        re.compile(
            r"\bsharp\s+image\s+forms?\b(?:\s+on\s+[^.,;]+)?",
            re.IGNORECASE,
        ),
        0,
    ),
    # The rule balances (or is left balancing) on the pivot.
    (
        re.compile(
            r"\b(?:rule|beam)\s+(?:balances?|is\s+left\s+to\s+"
            r"balance|remains\s+balanced)\b",
            re.IGNORECASE,
        ),
        0,
    ),
    # Pressure / volume / level changes under the pump.
    (
        re.compile(
            r"\b(?:gas\s+pressure|pressure|volume|liquid\s+"
            r"column(?:\s+height)?|level)\s+changes?\b",
            re.IGNORECASE,
        ),
        0,
    ),
    # Verb-first change: "change gas pressure", "change the
    # level" -- the quantity named is the thing that changes.
    (
        re.compile(
            r"\bchange\s+(?:the\s+)?"
            r"(gas\s+pressure|pressure|volume|temperature|"
            r"level|liquid\s+column(?:\s+height)?)\b",
            re.IGNORECASE,
        ),
        lambda m: f"The {m.group(1)} changes",
    ),
    # The mixture turns cloudy / changes colour.
    (
        re.compile(
            r"\b(?:mixture|solution|liquid|oil)\s+"
            r"(?:turns?|becomes?)\s+[^.,;]+",
            re.IGNORECASE,
        ),
        0,
    ),
    # Stirring until a state is reached: the state is the change.
    (
        re.compile(
            r"\b(?:stirred|mixed|stir|mix)[^.,;]{0,60}?"
            r"\buntil\s+([a-z]+)\b",
            re.IGNORECASE,
        ),
        lambda m: f"The mixture turns {m.group(1)}",
    ),
    # A colour change at an endpoint or on heating.
    (
        re.compile(
            r"\b(?:colour|color)\s+changes?\b(?:\s+to\s+[^.,;]+)?",
            re.IGNORECASE,
        ),
        0,
    ),
    # A line / mark is drawn or made on the paper.
    (
        re.compile(
            r"\b(?:line|ray|mark|point)\s+(?:is\s+)?"
            r"(?:drawn|made|marked)\b",
            re.IGNORECASE,
        ),
        0,
    ),
    # The load swings / oscillates once released.
    (
        re.compile(
            r"\b(bob|block|load|mass)\s+"
            r"(swing|oscillat|rotat)(?:e|es|ing)?\b",
            re.IGNORECASE,
        ),
        lambda m: (
            f"{m.group(1).capitalize()} "
            f"{m.group(2)}"
            f"{'es' if m.group(2).endswith('t') else 's'}"
        ),
    ),
    # A reading / value rises or falls.
    (
        re.compile(
            r"\b(?:reading|value|weight|temperature|voltage|"
            r"current|extension|level)\s+"
            r"(?:rises|falls|increases|decreases|changes)\b"
            r"(?:\s+to\s+[^.,;]+)?",
            re.IGNORECASE,
        ),
        0,
    ),
    # Something is observed to change, in the wording's own
    # words: "the X rises/falls/moves/slides ...".
    (
        re.compile(
            r"\b(?:the\s+)?([a-z][a-z ]{2,40}?)\s+"
            r"(rises|falls|increases|decreases|moves|slides|"
            r"rotates|turns|heats\s+up|cools|melts|boils|"
            r"grows|shrinks|expands|contracts)\b"
            r"(?:\s+[^.,;]{0,60})?",
            re.IGNORECASE,
        ),
        0,
    ),
)

_WEAK_EFFECT_CLAUSE_PATTERNS: tuple[tuple[re.Pattern, Any], ...] = (
    # A named device shows a stated value. The clause starts
    # at the device, never at the action verb ("Show ... meter
    # displaying 0.00" gives "Meter displaying 0.00").
    (
        re.compile(
            r"\b((?:voltmeter|ammeter|joulemeter|thermometer|"
            r"meter|display|gauge|balance|screen|table|board)"
            r"\s+(?:shows?|displays?|displaying|reads?)\s+"
            r"\d[\d.,]*\s*(?:cm|mm|m|kg|g|N|V|A|s|min|"
            r"J|°|degrees?)?)",
            re.IGNORECASE,
        ),
        1,
    ),
    # A bare displayed value, with no device named.
    (
        re.compile(
            r"\b(?:shows?|displays?|displaying|reads?)\s+"
            r"\d[\d.,]*\s*(?:cm|mm|m|kg|g|N|V|A|s|min|"
            r"J|°|degrees?)?(?:\s*\([^)]*\))?",
            re.IGNORECASE,
        ),
        0,
    ),
)

#: Quantity words and the instrument that reads them, so a
#: reading can be linked to a step that names the quantity in
#: other words ("voltage" is read on a "voltmeter"; "weight"
#: is the weight of a "mass"). Only used for the reading link,
#: never for scoring.
_QUANTITY_ALIASES: dict[str, str] = {
    "voltage": "voltmeter",
    "voltmeter": "voltage",
    "current": "ammeter",
    "ammeter": "current",
    "temperature": "thermometer",
    "thermometer": "temperature",
    "pressure": "gauge",
    "gauge": "pressure",
    "extension": "stretch",
    "stretch": "extension",
    "weight": "mass",
    "mass": "weight",
    "balance": "weight",
    "length": "rule",
    "rule": "length",
    "joule": "energy",
    "joules": "energy",
    "energy": "joule",
}

#: Words that make a step a reading step: the step takes,
#: records or shows a value. Only a reading step may link a
#: recovered reading -- a step that merely handles apparatus
#: never claims a value.
_READ_WORDS = frozenset(
    "read reads reading record records observe observes "
    "measure measures note notes check checks show shows "
    "display displays zero time timing write writes written".split()
)

#: Words that are qualifiers, not quantities: they must never
#: link a reading on their own ("final" in "Read final
#: temperature" must not link "joulemeter final").
_NON_QUANTITY_TOKENS = frozenset(
    "final initial reading readings value values result "
    "results table shown display observed measured first "
    "second third fourth fifth total average mean left "
    "right".split()
)

#: Unit strings that mean "no unit was recovered": shown as
#: no unit, never printed as a unit.
_NO_UNIT = frozenset(
    {"", "unspecified", "unknown", "none", "n/a", "-"}
)

#: Inferred effects, marked teacher-confirm: (trigger words,
#: required apparatus/wording words, effect). A rule fires
#: only when at least one trigger word AND at least one
#: required word (when any are listed) appear in the step
#: wording or its
#: apparatus refs. The effect is a standard consequence of the
#: action on that apparatus -- never a measurement, never a
#: value. "pour" alone is not enough to say where the liquid
#: goes; the receiving vessel must be named or implied by the
#: wording ("into ...").
#:
#: Conservative guards (2026-12-11 sweep fix -- the bleed):
#: the sweep found these generic effects applied where the
#: apparatus they name does not exist -- "The liquid level
#: rises" on solid yam slices, solid wax flakes and water down
#: a drain; "The spring extends further" in paint rolling (no
#: spring); "Current flows and the meter readings change" in
#: an iPhone screen repair (no meter). So an effect fires ONLY
#: when its required apparatus/material is actually present:
#:
#: - :data:`_INFERRED_EFFECT_BLOCKED`: words in the wording or
#:   refs that VETO the rule (the poured thing named as a
#:   solid, or the destination a drain -- solids and drains
#:   never raise a liquid level);
#: - :data:`_POUR_LIQUID_WORDS` / :data:`_POUR_VESSEL_WORDS`:
#:   the pour rule additionally needs a LIQUID named in the
#:   wording, or a receiving vessel named in the refs -- a
#:   liquid poured into a named vessel, nothing else;
#: - :data:`_INFERRED_EFFECT_REFS_REQUIRED`: words that must
#:   appear in the APPARATUS REFS themselves, not merely in
#:   the wording (a verb like "load" in "load the roller with
#:   paint" is not a load on a spring; "battery" mentioned
#:   while disconnecting a phone is not a metered circuit;
#:   "the balance" in the effect needs a balance in the refs).
#: When in doubt the rule does NOT fire: the effect stays
#: absent / teacher-confirm rather than wrong.
_INFERRED_EFFECTS: tuple[tuple[tuple[str, ...], tuple[str, ...], str], ...] = (
    (
        ("pour", "poured", "decant", "decanted"),
        ("into",),
        "The liquid level rises in the receiving vessel",
    ),
    (
        ("dropwise", "drop by drop", "titrate", "titrated",
         "titration"),
        (),
        "The liquid level in the flask rises as titre is added",
    ),
    (
        ("heat", "heated", "warm", "warmed", "boil", "boiled"),
        ("liquid", "water", "oil", "beaker", "flask", "solution"),
        "The temperature rises",
    ),
    (
        ("add", "added", "place", "placed"),
        ("spring", "mass", "load"),
        "The spring extends further",
    ),
    (
        ("immerse", "immersed", "lower", "lowered", "submerge",
         "submerged", "dip", "dipped"),
        ("weight", "mass", "solid", "stone"),
        "The apparent weight falls — upthrust acts on the "
        "immersed weight",
    ),
    (
        ("release", "released", "let go"),
        ("bob", "pendulum"),
        "The bob swings",
    ),
    (
        ("release", "released", "let go", "remove", "removed"),
        ("rule", "pivot"),
        "The rule balances or tips on the pivot",
    ),
    (
        ("connect", "connected", "energise", "energize",
         "switch on"),
        ("circuit", "meter", "battery", "wire"),
        "Current flows and the meter readings change",
    ),
    (
        ("stir", "stirred", "mix", "mixed", "shake", "shaken",
         "swirl", "swirled"),
        (),
        "The contents mix",
    ),
    (
        ("focus", "focused", "focussed"),
        ("lens", "screen", "image"),
        "The image sharpens on the screen",
    ),
    (
        ("slide", "slid", "move", "moved"),
        ("mass", "pivot", "rule"),
        "The balance point shifts",
    ),
    (
        ("hang", "hung", "attach", "attached", "suspend",
         "suspended"),
        ("weight", "mass"),
        "The weight hangs from the balance",
    ),    (
        ("write", "writes", "record", "records", "note", "noted"),
        ("table", "board", "notebook", "paper"),
        "The readings are written down",
    ),
)


#: Words that VETO an inferred effect, keyed by the effect
#: they veto. Checked against the wording AND the apparatus
#: refs: the poured thing named as a solid (yam slices, wax
#: flakes, cut root pieces, vegetables) or the destination
#: named as a drain means the pour did not raise a liquid
#: level anywhere.
_INFERRED_EFFECT_BLOCKED: dict[str, tuple[str, ...]] = {
    "The liquid level rises in the receiving vessel": (
        "drain",
        "yam",
        "wax",
        "flake",
        "slice",
        "solid",
        "pieces",
        "chunks",
        "cubes",
        "vegetable",
        "veg",
        "veggies",
        "grain",
        "root",
    ),
}

#: What the pour rule additionally needs: a LIQUID named in
#: the wording, or a receiving vessel named in the apparatus
#: refs. One of the two must hold -- pouring an unnamed thing
#: into an unnamed place says nothing about a liquid level.
_POUR_LIQUID_WORDS: tuple[str, ...] = (
    "liquid",
    "water",
    "oil",
    "solution",
    "milk",
    "juice",
    "tea",
    "batter",
    "sauce",
    "broth",
    "stock",
    "cream",
    "acid",
    "alcohol",
)
_POUR_VESSEL_WORDS: tuple[str, ...] = (
    "beaker",
    "flask",
    "jug",
    "cup",
    "bowl",
    "container",
    "vessel",
    "pot",
    "pan",
    "jar",
    "bottle",
    "cylinder",
    "tank",
)

#: Words that must appear in the APPARATUS REFS themselves
#: (not merely in the wording), keyed by effect. A spring
#: effect needs a spring or a mass among the refs -- "load
#: the roller" is a verb, not a load on a spring. A current /
#: meter effect needs a meter or a circuit among the refs --
#: a battery mentioned while disconnecting a phone is not a
#: metered circuit. A hanging-from-the-balance effect needs
#: a balance among the refs.
_INFERRED_EFFECT_REFS_REQUIRED: dict[str, tuple[str, ...]] = {
    "The spring extends further": ("spring", "mass"),
    "Current flows and the meter readings change": (
        "meter",
        "circuit",
        "ammeter",
        "voltmeter",
    ),
    "The weight hangs from the balance": ("balance",),
}


def _word_in(word: str, haystack: str) -> bool:
    """Whole-word match, plural-tolerant ("weights" counts as
    "weight")."""
    return re.search(
        rf"\b{re.escape(word)}s?\b", haystack
    ) is not None


def _effect_clause(wording: str, patterns) -> str:
    """The visible change the wording itself states under
    ``patterns``, or "". The first matching pattern wins; the
    returned clause is the wording's own words, cleaned."""
    for pattern, extractor in patterns:
        match = pattern.search(wording)
        if match is None:
            continue
        if callable(extractor):
            clause = extractor(match)
        elif isinstance(extractor, int):
            clause = match.group(extractor)
        else:
            clause = match.group(0)
        cleaned = _ce_clean(clause)
        if cleaned:
            return cleaned
    return ""


def _reading_for_step(
    wording: str, readings: tuple, action: str = ""
) -> Optional[dict]:
    """The recovered reading this step produced, or None.

    Only a reading step may link a reading: the step's action
    is "read", or its wording takes, records or shows a value.
    The link is the UNIQUE best match by shared quantity
    tokens (a number in the wording that also appears in the
    reading's name counts double -- "200g" names the 200 g
    reading, not the 50 g one). A tie is ambiguous and links
    nothing: the step may have produced several of the
    readings, and guessing which one would invent evidence.
    Qualifier words ("final", "initial") never link, and
    position in the procedure is never used to link a reading.
    """
    lowered = wording.lower()
    if str(action or "").strip().lower() != "read" and not any(
        re.search(rf"\b{re.escape(word)}\b", lowered)
        for word in _READ_WORDS
    ):
        return None
    tokens = {
        _stem(word)
        for word in _TOKEN.findall(lowered)
        if len(word) >= 4
        and word not in _STOPWORDS
        and word not in _NON_QUANTITY_TOKENS
    }
    numbers = set(re.findall(r"\d+(?:\.\d+)?", lowered))
    if not tokens and not numbers:
        return None
    expanded = set(tokens)
    for token in tokens:
        alias = _QUANTITY_ALIASES.get(token)
        if alias:
            expanded.add(_stem(alias))
    best: Optional[dict] = None
    best_score = 0
    tied = False
    for reading in readings:
        if not isinstance(reading, dict):
            continue
        name = str(reading.get("name") or "")
        if not name:
            continue
        name_lower = name.lower()
        name_tokens = {
            _stem(word)
            for word in _TOKEN.findall(name_lower)
            if len(word) >= 4
            and word not in _STOPWORDS
            and word not in _NON_QUANTITY_TOKENS
        }
        score = len(
            (tokens & name_tokens) | (expanded & name_tokens)
        )
        name_numbers = set(
            re.findall(r"\d+(?:\.\d+)?", name_lower)
        )
        if numbers & name_numbers:
            score += 2
        if score > best_score:
            best, best_score, tied = reading, score, False
        elif score == best_score and score > 0:
            tied = True
    if best is None or best_score == 0 or tied:
        return None
    return best


def _inferred_effect(wording: str, refs_text: str) -> str:
    """The standard consequence of the action on the apparatus
    named, or "": only fires when the wording or the apparatus
    refs name both the action and the thing it acts on -- and
    only when the conservative guards pass:

    - a blocked word (a solid poured, a drain as destination)
      vetoes the rule outright;
    - a rule with refs-required words needs one of them in the
      APPARATUS REFS, not merely in the wording;
    - the pour rule additionally needs a liquid named in the
      wording or a receiving vessel named in the refs.

    When in doubt the rule does not fire: the effect stays
    absent for the teacher rather than wrong."""
    haystack = f" {wording.lower()} {refs_text.lower()} "
    refs = f" {refs_text.lower()} "
    for triggers, required, effect in _INFERRED_EFFECTS:
        if not any(
            _word_in(trigger, haystack) for trigger in triggers
        ):
            continue
        if required and not any(
            _word_in(word, haystack) for word in required
        ):
            continue
        blocked = _INFERRED_EFFECT_BLOCKED.get(effect, ())
        if any(_word_in(word, haystack) for word in blocked):
            continue
        refs_required = _INFERRED_EFFECT_REFS_REQUIRED.get(effect, ())
        if refs_required and not any(
            _word_in(word, refs) for word in refs_required
        ):
            continue
        if effect == "The liquid level rises in the receiving vessel":
            liquid_named = any(
                _word_in(word, haystack) for word in _POUR_LIQUID_WORDS
            )
            vessel_named = any(
                _word_in(word, refs) for word in _POUR_VESSEL_WORDS
            )
            if not liquid_named and not vessel_named:
                continue
        return effect
    return ""


def extract_cause_effect(
    *,
    action: str = "",
    title: str = "",
    wording: str = "",
    apparatus_refs: tuple = (),
    readings: tuple = (),
    expected_observation: str = "",
) -> CauseEffect:
    """The cause -> effect pair for one procedure action.

    ``cause`` is the action as worded (the step's title, else
    its action label). ``effect`` is resolved in this order,
    and the first hit decides the source:

    1. the step's own ``expected_observation`` when it states
       a real observable (library template data) -- recovered;
    2. a strong change clause the wording itself states ("the
       spring extends further", "the table shows 3 cm") --
       recovered;
    3. a recovered reading whose quantity the wording names
       ("Extension at 1.0 N = 3.0 cm") -- recovered;
    4. a weak clause: a named device showing a stated value
       ("Meter displaying 0.00") -- recovered;
    5. a standard consequence of the action on the apparatus
       named ("pour" -> the level rises) -- teacher_confirm;
    6. otherwise the effect is ABSENT: an empty effect, never
       a plausible change invented for the step.

    The order is the guarantee: a step's own stated outcome
    (its expected observation, or a change clause its wording
    states) is NEVER overwritten by a generic inferred effect
    -- the inference only fires when the step states no
    outcome of its own.

    A step that only shows, explains or points ("Show
    voltmeter", "Explain instructions on board") has no
    observable change in the evidence, so it comes out absent
    -- the teacher confirms what, if anything, should be
    observed there.
    """
    cause = _ce_clean(title, 120)
    if not cause:
        label = str(action or "").strip().lower()
        cause = label.capitalize() if label else ""
    if not cause:
        return CauseEffect(cause="", effect="", source="absent")

    expected = _ce_clean(expected_observation, 160)
    if expected and _TEACHER_CONFIRM_PLACEHOLDER not in expected.lower():
        return CauseEffect(
            cause=cause,
            effect=expected,
            source="recovered",
            evidence="template expected observation",
        )

    text = " ".join(
        part for part in (title, wording) if str(part).strip()
    )
    clause = _effect_clause(text, _STRONG_EFFECT_CLAUSE_PATTERNS)
    if clause:
        return CauseEffect(
            cause=cause,
            effect=clause,
            source="recovered",
            evidence=f"wording states: {clause}",
        )

    reading = _reading_for_step(
        text, tuple(readings or ()), action=action
    )
    if reading is not None:
        value = reading.get("value")
        unit = str(reading.get("unit") or "").strip()
        if unit.lower() in _NO_UNIT:
            unit = ""
        name = str(reading.get("name") or "").strip()
        if isinstance(value, (int, float)) and not isinstance(
            value, bool
        ):
            shown = f"{name} = {value:g}"
            if unit:
                shown += f" {unit}"
        else:
            shown = name
        return CauseEffect(
            cause=cause,
            effect=_ce_clean(f"The reading is {shown}", 160),
            source="recovered",
            evidence=f"recovered reading: {shown}",
        )

    weak = _effect_clause(text, _WEAK_EFFECT_CLAUSE_PATTERNS)
    if weak:
        return CauseEffect(
            cause=cause,
            effect=weak,
            source="recovered",
            evidence=f"wording states: {weak}",
        )

    refs_text = " ".join(str(ref) for ref in (apparatus_refs or ()))
    inferred = _inferred_effect(text, refs_text)
    if inferred:
        return CauseEffect(
            cause=cause,
            effect=inferred,
            source="teacher_confirm",
            evidence="inferred from the action wording and apparatus",
        )

    return CauseEffect(cause=cause, effect="", source="absent")


def cause_effect_for_step(step: dict, readings: tuple = ()) -> dict:
    """The cause -> effect pair for one step dict (generated
    or library), as a plain dict.

    A generated step carries title + narration (+ detail) +
    motion primitives + apparatus refs; a library step also
    carries expected_observation, which is its recovered
    effect when it states a real observable. ``readings`` is
    the recovered readings list the step's value may link to.
    """
    if not isinstance(step, dict):
        return CauseEffect(
            cause="", effect="", source="absent"
        ).to_dict()
    primitives = step.get("motion_primitives") or []
    action = ""
    if primitives and isinstance(primitives[0], dict):
        action = str(primitives[0].get("type") or "")
    elif primitives and isinstance(primitives[0], str):
        action = primitives[0]
    if not action:
        action = str(step.get("action") or "")
    wording = " ".join(
        str(step.get(field) or "")
        for field in ("narration", "detail", "description")
    )
    refs = step.get("apparatus_refs") or step.get("apparatus") or ()
    if isinstance(refs, str):
        refs = (refs,)
    return extract_cause_effect(
        action=action,
        title=str(step.get("title") or ""),
        wording=wording,
        apparatus_refs=tuple(refs),
        readings=tuple(readings or ()),
        expected_observation=str(
            step.get("expected_observation") or ""
        ),
    ).to_dict()


#: Solid materials a liquid-level effect must never be
#: attached to: a stated "level rises" is about a liquid,
#: and a step working on a solid (sand poured into a tray)
#: does not gain a liquid effect from the narration.
_SOLID_MATERIAL_WORDS = (
    "sand", "powder", "flour", "soil", "clay", "granules",
    "pellets", "crystals", "sugar", "salt", "rice", "gravel",
    "cement", "plaster", "dough",
)
_LIQUID_WORDS = (
    "water", "oil", "liquid", "solution", "acid", "milk",
    "juice", "tea", "soup", "dye", "paint", "ink", "fuel",
    "alcohol", "vinegar", "syrup", "cream", "broth", "sauce",
    "ethanol", "glycerol",
)


def _match_stems(word: str) -> set:
    """Stems for transcript step matching: plural plus verb
    endings, so "heated" / "heating" / "heats" all meet
    "heat" and "melts" meets "melt". An -ing/-ed stem also
    carries its e-restored form ("making" -> "mak" and
    "make"). Applied identically on both sides of a match."""
    word = str(word or "").lower()
    stem = _stem(word)
    stems = {stem}
    base = stem
    if len(base) > 4 and base.endswith("ing"):
        base = base[:-3]
    elif len(base) > 3 and base.endswith("ed"):
        base = base[:-2]
    if base != stem:
        if (
            len(base) >= 3
            and base[-1] == base[-2]
            and base[-1] not in "aeiou"
        ):
            base = base[:-1]
        stems.add(base)
        stems.add(base + "e")
    return stems


def _content_tokens(text: str) -> set:
    tokens: set = set()
    for word in _TOKEN.findall(str(text or "").lower()):
        if len(word) >= 3 and word not in _STOPWORDS:
            tokens |= _match_stems(word)
    return tokens


#: Action synonym groups for transcript step matching: a
#: step that "shoots" and a narration that says "release"
#: state the same action. Matching expands the step's
#: tokens with the group of any action word it carries.
_ACTION_SYNONYMS: tuple[frozenset, ...] = (
    frozenset({"shoot", "throw", "launch", "release", "toss"}),
    frozenset({"grasp", "hold", "grip", "pick", "grab"}),
    frozenset({"pour", "fill", "dispense", "decant"}),
    frozenset({"stir", "mix", "whisk", "blend"}),
    frozenset({"heat", "warm", "boil", "melt"}),
    frozenset({"cool", "chill", "freeze"}),
    frozenset({"cut", "slice", "chop", "trim"}),
    frozenset({"lift", "raise", "lower", "hang"}),
    frozenset({"read", "measure", "record", "observe",
               "watch", "see", "note"}),
    frozenset({"place", "put", "set", "position"}),
    frozenset({"move", "slide", "push", "pull", "carry"}),
    frozenset({"turn", "rotate", "spin", "twist"}),
    frozenset({"press", "squeeze", "compress", "push"}),
    frozenset({"add", "insert", "drop"}),
    frozenset({"open", "close", "switch"}),
)


def _expanded_step_tokens(step_tokens: set) -> set:
    expanded = set(step_tokens)
    for group in _ACTION_SYNONYMS:
        stems: set = set()
        for word in group:
            stems |= _match_stems(word)
        if step_tokens & stems:
            expanded |= stems
    return expanded


def transcript_effect_match(step: dict, transcript_effects):
    """The best transcript-stated cause -> effect match for
    one step as ``(pair, score, span)``, or None. ``score``
    is the (primary, span) overlap the caller uses to assign
    each stated pair to its best step across the whole
    procedure. See :func:`transcript_effect_for_step`."""
    if not isinstance(step, dict):
        return None
    step_text = " ".join(
        str(step.get(field) or "")
        for field in ("title", "narration", "detail", "description")
    )
    refs = step.get("apparatus_refs") or step.get("apparatus") or ()
    if isinstance(refs, str):
        refs = (refs,)
    refs_text = " ".join(str(ref) for ref in refs)
    step_tokens = _expanded_step_tokens(
        _content_tokens(f"{step_text} {refs_text}")
    )
    if not step_tokens:
        return None
    best: dict | None = None
    best_score: tuple = (0, 0)
    tied = False
    for entry in transcript_effects or ():
        if not isinstance(entry, dict):
            continue
        effect = str(entry.get("effect") or "").strip()
        span = str(entry.get("span") or "").strip()
        if not effect or not span:
            continue
        lowered_effect = effect.lower()
        if "level" in lowered_effect and (
            "rises" in lowered_effect or "falls" in lowered_effect
        ):
            haystack = f" {step_text.lower()} {refs_text.lower()} "
            if any(
                _word_in(word, haystack)
                for word in _SOLID_MATERIAL_WORDS
            ) and not any(
                _word_in(word, haystack) for word in _LIQUID_WORDS
            ):
                continue
        # Primary score: the statement's own cause clause
        # (unless borrowed from the previous sentence) plus
        # its effect clause. Secondary: the whole span. A
        # borrowed cause must not let an outcome statement
        # outscore the statement that actually names this
        # step's action. Scores count matched WORDS, not
        # stems: one word's stem variants are one match.
        def _matched_words(text: str) -> int:
            words = {
                word
                for word in _TOKEN.findall(text.lower())
                if len(word) >= 3 and word not in _STOPWORDS
            }
            return sum(
                1
                for word in words
                if _match_stems(word) & step_tokens
            )

        primary_text = effect
        if not entry.get("cause_from_previous"):
            primary_text = (
                f"{entry.get('cause') or ''} {effect}"
            )
        primary = _matched_words(primary_text)
        span_score = _matched_words(span)
        score = (primary, span_score)
        if score > best_score:
            best, best_score, tied = entry, score, False
        elif score == best_score and score != (0, 0):
            tied = True
    if best is None or tied:
        return None
    primary, span_score = best_score
    if primary < 2 and not (primary >= 1 and span_score >= 3):
        return None
    cause = _ce_clean(
        str(step.get("title") or ""), 120
    ) or _ce_clean(str(best.get("cause") or ""), 120)
    pair = {
        "cause": cause,
        "effect": _ce_clean(str(best.get("effect") or ""), 160),
        "source": "recovered",
        "evidence": f"transcript states: {best.get('span')}",
    }
    return pair, best_score, str(best.get("span") or "")


def transcript_effect_for_step(step: dict, transcript_effects) -> dict | None:
    """The transcript-stated cause -> effect pair for one
    step, or None.

    A narration statement ("when you release the bob, it
    swings") is recovered evidence for the step whose own
    wording it matches: the match is the UNIQUE best overlap
    of content tokens between the step (title, wording,
    apparatus refs, action synonyms) and the statement's
    own cause and effect clauses -- a tie or a one-word
    overlap matches nothing, because attaching a stated
    effect to the wrong step would invent evidence. The
    liquid-level guard applies as it does to inference: a
    level effect is never attached to a step working on a
    solid with no liquid named. The returned pair is
    recovered, evidenced by the statement's verbatim span;
    precedence against corrected and wording-stated effects
    is the caller's (a corrected effect is never
    overwritten by this)."""
    match = transcript_effect_match(step, transcript_effects)
    return match[0] if match is not None else None


def cause_effect_summary(items) -> dict:
    """Coverage counts over cause -> effect pairs: how many
    steps have a recovered effect, how many a teacher-confirm
    inference, how many none at all."""
    counts = {"total": 0, "recovered": 0, "teacher_confirm": 0,
              "fitted": 0, "absent": 0}
    for item in items or ():
        source = (
            item.get("source") if isinstance(item, dict)
            else getattr(item, "source", None)
        )
        counts["total"] += 1
        if source in counts:
            counts[source] += 1
        else:
            counts["absent"] += 1
    return counts
