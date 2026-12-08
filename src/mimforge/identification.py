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
2. TRANSCRIPT (weight 0.30) -- keyword overlap between the
   narration and the template's own words (the same tokeniser as
   ``structuring``), plus a counting/timing detector: a run of
   counted numbers in the narration favours templates whose own
   steps name timing (time / oscillation / period / stopwatch).
   Counting alone never identifies a practical -- it only says
   the video times something.
3. MOTION (weight 0.20) -- the perception signature: a genuine
   period (``perception.analyse_periodic`` survived its
   three-crossing guard) favours oscillation templates; a track
   with no period favours static-readings templates; no track at
   all is no evidence either way.

Decision rule -- a proposal is made only when ALL FIVE hold:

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
  HIGH floor, so no live proposal sits below HIGH.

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
    "IdentificationEvidence",
    "IdentificationProposal",
    "MOTION_WEIGHT",
    "PROPOSE_MIN_APPARATUS",
    "PROPOSE_MIN_CONFIDENCE",
    "PROPOSE_MIN_MARGIN",
    "TRANSCRIPT_WEIGHT",
    "TemplateScore",
    "build_analyse_client",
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
#: (stopwatch / count / timing).
_TIMING_TOKENS = frozenset(
    "timing timed stopwatch oscillation oscillations oscillate "
    "swing swings period periodic count counting".split()
)
#: Words that name oscillation in a template's own steps. A
#: genuine period favours these templates; a static track
#: favours the rest.
_OSCILLATION_TOKENS = frozenset(
    "oscillation oscillations oscillate swing swings period periodic".split()
)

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
    stopwords. Numbers stay -- a counted "20" is evidence."""
    return {
        _stem(word)
        for word in _TOKEN.findall((text or "").lower())
        if word not in _STOPWORDS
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
    item's name)."""
    item = _normalised(item_name)
    evidence = _normalised(evidence_name)
    if not item or not evidence:
        return False
    item_words = _ordered_words(item_name)
    evidence_words = _ordered_words(evidence_name)
    if _contains_run(item_words, evidence_words) or _contains_run(
        evidence_words, item_words
    ):
        return True
    item_tokens = _tokens(item_name)
    evidence_tokens = _tokens(evidence_name)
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
    track=None, periodic=None
) -> str:
    """The motion signature for the import path's own figures:
    "periodic" when a period was recovered, "static" when a track
    exists but no period was, "none" when there is no track at
    all."""
    if periodic is not None:
        return "periodic"
    if track is not None:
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
    however high its combined score.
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
        }


def _df(
    item_name: str, profiles: list[_TemplateProfile]
) -> int:
    """Document frequency of an apparatus item across the
    registry: how many templates carry THIS apparatus. A
    template carries the item only when one of its (durable,
    identification) apparatus items is recognised by
    :func:`_names_match` as the same apparatus -- never merely
    because the names share a token. A spring balance is not a
    spiral spring, so neither steals the other's
    distinctiveness by sharing the word "spring"; a slotted
    mass IS the slotted masses with hanger, and thread IS the
    thread loops, so those are shared apparatus with df above
    1. An item carried by one template alone has df 1 -- it is
    distinctive, the one thing that names its practical; an
    item every template carries has df equal to the registry
    size and discriminates nothing. The match is asked both
    ways round so the relation is symmetric: if template B
    carries template A's item, template A carries B's."""
    if not _tokens(item_name):
        return len(profiles)
    found = 0
    for profile in profiles:
        for other in profile.apparatus:
            if _names_match(item_name, other) or _names_match(
                other, item_name
            ):
                found += 1
                break
    return max(1, found)


def score_templates(
    evidence: IdentificationEvidence,
    templates: Optional[list] = None,
) -> list[TemplateScore]:
    """Score every registered template against the evidence.

    Apparatus: inverse-document-frequency over the registry --
    an item shared by every template is worth nothing as a
    discriminator; an item one template alone carries is worth
    the most. Worker-named apparatus counts in full; apparatus
    the narration itself names counts half. Transcript: Jaccard
    overlap with the template's own words, scaled so a real
    match reaches 1, plus the counting bonus for timing
    templates. Motion: a genuine period favours oscillation
    templates; a static track favours static-readings templates;
    no track is no evidence.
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

        # --- transcript: Jaccard with the template's own words,
        #     scaled, plus the counting bonus for timing templates.
        #     Pure numbers are left out of the overlap: a counted
        #     "16" or "20" in the narration would otherwise match
        #     any template that happens to list those values
        #     (16 cm, 20 oscillations) -- coincidence, not topic.
        #     Numbers are judged separately, by the counting run.
        profile_words = _word_tokens(" ".join(sorted(profile.text_tokens)))
        union = transcript_tokens | profile_words
        inter = transcript_tokens & profile_words
        jaccard = len(inter) / len(union) if union else 0.0
        transcript_score = min(1.0, jaccard / 0.10)
        if counting is not None and profile.has_timing:
            transcript_score = min(1.0, transcript_score + 0.5)
        # The Worker's procedure summary is narration about the
        # video too: its words count toward the template match.
        if worker_text_tokens:
            worker_union = worker_text_tokens | profile_words
            worker_inter = worker_text_tokens & profile_words
            worker_jaccard = (
                len(worker_inter) / len(worker_union) if worker_union else 0.0
            )
            transcript_score = max(
                transcript_score, min(1.0, worker_jaccard / 0.10)
            )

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
    top = scores[0]
    runner_up = scores[1] if len(scores) > 1 else None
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
        if top.combined < PROPOSE_MIN_CONFIDENCE:
            reasons.append(
                f"the best match ({top.title}) scored "
                f"{top.combined:.2f}, below the "
                f"{PROPOSE_MIN_CONFIDENCE:.2f} needed to claim a "
                "match -- the evidence is not strong enough to "
                "say which practical this is"
            )
        if margin < PROPOSE_MIN_MARGIN:
            reasons.append(
                f"the lead over the next match is only {margin:.2f}, "
                f"below the {PROPOSE_MIN_MARGIN:.2f} margin"
            )
        if top.apparatus < PROPOSE_MIN_APPARATUS:
            reasons.append(
                f"the best match's apparatus score is only "
                f"{top.apparatus:.2f} -- no apparatus was identified "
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
                f"{top.combined:.2f}), not {candidate_title} -- no "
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
            f"{top.title} leads the next match by {margin:.2f} "
            f"at confidence {top.combined:.2f}."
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
    """The candidate list, in plain words, for the Worker's
    hints field: the station answers within the app's library,
    it does not invent a practical."""
    profiles = _load_profiles(templates)
    titles = [profile.title for profile in profiles if profile.title]
    if not titles:
        return ""
    return (
        "The practical is one of these, or none of them: "
        + "; ".join(titles)
        + ". Name only the apparatus you can see."
    )


def refine_with_worker(
    evidence: IdentificationEvidence,
    *,
    sampled_frames=None,
    duration_s: Optional[float] = None,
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
    try:
        if service is not None:
            result = service.analyse_video(
                sampled_frames=sampled_frames,
                duration_s=duration_s,
                hints=_hints_for(templates),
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
                frames, float(duration_s), hints=_hints_for(templates)
            )
    except Exception:
        local.worker_status = "unavailable"
        local.evidence_list = list(local.evidence_list) + [
            "The video analysis could not be reached -- the local "
            "proposal stands."
        ]
        return local

    status = getattr(result, "status", "unavailable")
    if status != "ok" or getattr(result, "analysis", None) is None:
        local.worker_status = status if isinstance(status, str) else "unavailable"
        local.evidence_list = list(local.evidence_list) + [
            f"The video analysis answered '{local.worker_status}' -- "
            "the local proposal stands."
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
    refined.worker_apparatus = tuple(names)
    refined.worker_sequence = getattr(analysis, "sequence", "") or ""
    refined.evidence_list = list(refined.evidence_list) + [
        "Refined by the video analysis of the sampled frames."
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
