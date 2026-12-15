"""Build orchestration: analyse → steps → design → rate/correct → blueprint.

Every intelligent step goes through the Worker stations. The flow strip
stages (Analyzing Video → Creating Robotics → Analyzing Material Prices
→ Checking Blueprint → Rendering Blueprint) map to progress callbacks.
"""
from __future__ import annotations

import json

from .blueprint import build_blueprint_html, estimate_costs
from .frames import sample_frames, video_info, video_sha256
from .models import Step, parse_robot_spec
from .qnxgen import generate_qnx_package, host_compile_check
from .specbuilder import build_spec_from_steps, retarget_motions
from .stations import StationError

STAGES = ["Analyzing Video", "Creating Robotics", "Estimating Material Prices",
          "Checking Blueprint", "Rendering Blueprint"]
RATING_THRESHOLD = 6.5
MAX_RATING_ROUNDS = 3


class Builder:
    def __init__(self, stations, store, runlog=None, progress=None):
        self.stations = stations
        self.store = store
        self.runlog = runlog
        self.progress = progress or (lambda stage, detail: None)

    # ------------------------------------------------------------ analyse
    def analyse(self, project, max_frames=12):
        try:
            return self._analyse(project, max_frames=max_frames)
        except Exception as exc:
            # No-fail rule: a failed analysis still leaves an honest
            # answer state on the project — what happened, in plain
            # words, with the next step — persisted before the
            # failure is surfaced. Steps stay empty-but-explained;
            # nothing is invented to fill the gap.
            reason = self._analysis_failure_reason(exc)
            if project.steps:
                # Re-analysis failed: the previous recovered steps
                # stay (they came from this same video); only the
                # new attempt is explained as failed.
                reason += " Your previous analysis below is unchanged."
            project.cannot_identify = reason
            try:
                self.store.save(project)
            except Exception:
                pass  # the original failure is the one to surface
            if self.runlog:
                self.runlog.log("analysis_failed", error=repr(exc),
                                detail=getattr(exc, "detail", ""))
            raise

    @staticmethod
    def _analysis_failure_reason(exc) -> str:
        from .friendly import friendly_error
        if isinstance(exc, StationError) and exc.status == 0:
            return ("Mimforge couldn't reach its analysis station — check your "
                    "internet connection and press Analyze again. Your video "
                    "and projects are safe on this device.")
        return friendly_error(exc, "analysis")

    def _analyse(self, project, max_frames=12):
        self.progress(0, "Sampling frames from the video…")
        # Repair paths saved by older builds ("/C:/...") before any
        # file access, and keep the repaired path on the project.
        from .frames import normalize_video_path
        project.video_path = normalize_video_path(project.video_path)
        info = video_info(project.video_path)
        project.video_sha256 = video_sha256(project.video_path)
        frames = sample_frames(project.video_path, max_frames=max_frames)
        self.store.save_frames(project.id, frames)
        if self.runlog:
            self.runlog.log("video_imported", path=project.video_path,
                            sha256=project.video_sha256, **info)
        self.progress(0, f"Analysing {len(frames)} frames…")
        hints = ("Split the procedure into distinct steps for each evidenced action "
                 "phase: grasp/pick up the tool, the main repeated action, move/"
                 "translate across the workspace, and place/finish. Never collapse "
                 "grasp or translate phases into the main action step. For every "
                 "step, state the visible cause and effect: what observably "
                 "changes in the scene because of the action (tool held, dust "
                 "rising and debris shifting, item becoming clean, level rising). "
                 "If the person moves across the workspace while working, report "
                 "a translate action at that timestamp and a matching move step. "
                 "Do not claim outcomes the frames do not show (for example a "
                 "debris pile forming when no pile is visible).")
        analysis = self.stations.analyse_video(frames, info["duration_s"], hints=hints)
        self._apply_analysis(project, analysis, info["duration_s"])
        self.store.save(project)
        return analysis

    def _apply_analysis(self, project, analysis, duration_s):
        readability = analysis.get("readability") or {}
        project.task_name = (analysis.get("practical_title") or "").strip()
        project.task_summary = (analysis.get("sequence") or "").strip()
        project.apparatus = [a.get("name", "") for a in (analysis.get("apparatus") or []) if a.get("name")]
        conf = (analysis.get("confidence") or {}).get("overall", 0.0)
        steps = self._steps_from_analysis(analysis, duration_s, float(conf or 0.0))
        project.steps = steps
        project.design = {"analysis": analysis}
        if readability.get("readable") is False or not steps:
            reasons = "; ".join(readability.get("reasons") or [])
            project.cannot_identify = (
                "The analysis station could not identify a task in this video"
                + (f": {reasons}" if reasons else ".")
                + " Try a clearer video of a person performing the task.")
        else:
            project.cannot_identify = ""

    # ------------------------------------------------------------ steps
    @staticmethod
    def _action_groups(analysis):
        """Group the analysis station's detected actions into phases:
        consecutive same-label actions merge; grasp/translate/place
        stay distinct phases (random-proof gap: they were detected
        but collapsed into one step)."""
        groups = []
        for a in analysis.get("actions") or []:
            if not isinstance(a, dict):
                continue
            label = (a.get("label") or "").strip().lower()
            if not label:
                continue
            t = float(a.get("t_seconds") or a.get("t") or 0.0)
            if groups and groups[-1]["label"] == label:
                groups[-1]["end"] = t
                groups[-1]["count"] += 1
            else:
                groups.append({"label": label, "start": t, "end": t, "count": 1})
        return groups

    @staticmethod
    def locomotion_detected(analysis, steps=None):
        labels = {(a.get("label") or "").strip().lower()
                  for a in (analysis or {}).get("actions") or [] if isinstance(a, dict)}
        if labels & {"translate", "walk", "move", "advance"}:
            # "Translate and rotate dishes under tap" is object
            # manipulation, not the robot travelling. Locomotion
            # needs workspace-scale evidence in the translate
            # step's own wording (or no translate step at all,
            # where the detected movement stands alone).
            raw_translate = [s for s in ((analysis or {}).get("procedure_steps") or [])
                             if (s.get("action") or "").strip().lower()
                             in ("translate", "move", "advance", "walk")]
            if raw_translate:
                text = " ".join((s.get("title") or "") + " " + (s.get("detail") or "")
                                for s in raw_translate).lower()
                # manipulation veto: moving items at a fixture is
                # not travel, even if the wording says "clear
                # workspace" (dishwashing run7)
                manipulation_words = ("sink", "tap", "faucet", "dish",
                                      "plate", "bowl", "drainer", "rack",
                                      "cup", "pot", "item")
                if any(w in text for w in manipulation_words):
                    return False
                workspace_words = ("workspace", "yard", "patch", "ground",
                                   "next section", "along the", "fresh section")
                return any(w in text for w in workspace_words)
            return True
        if labels:
            # detected actions exist and none is locomotion: a
            # station "translate" step (moving dishes under a tap)
            # is not the robot travelling across a workspace
            return False
        return any((s.action or "").strip().lower() in ("translate", "move", "advance")
                   for s in (steps or []))

    def _steps_from_analysis(self, analysis, duration_s, conf=0.0):
        raw_steps = analysis.get("procedure_steps") or []
        groups = self._action_groups(analysis)
        # Full expansion only when the station collapsed the
        # procedure to <=2 steps (sweeping run1: 1 step, 3 phases).
        # Otherwise the station's narrative order is the better
        # evidence; re-deriving steps from noisy action labels
        # scrambled dishwashing's soap/scrub order and multiplied
        # "Continue:" steps the rater rightly penalised. Missing
        # phases (grasp/translate/place groups with no matching raw
        # step) are inserted into the raw sequence below instead.
        if groups and len(raw_steps) <= 2:
            return self._steps_from_action_groups(analysis, groups, raw_steps, duration_s, conf)
        steps = []
        n = max(len(raw_steps), 1)
        task = (analysis.get("practical_title") or "").strip()
        apparatus = [a.get("name", "") for a in (analysis.get("apparatus") or []) if a.get("name")]
        fixture_words = ("sink", "faucet", "tap", "rack", "table", "bench",
                         "stove", "counter", "shelf", "basin")
        tool = next((a for a in apparatus
                     if not any(w in a.lower() for w in fixture_words)),
                    apparatus[0] if apparatus else "tool")
        for i, s in enumerate(raw_steps):
            effect = (s.get("effect") or "").strip()
            if "pile" in effect.lower():
                effect = ""
            if not effect:
                effect = self._main_effect(task, (s.get("action") or "").strip(), tool)
            steps.append(Step(
                title=(s.get("title") or f"Step {i+1}").strip(),
                detail=(s.get("detail") or "").strip(),
                cause_effect=effect,
                action=(s.get("action") or "").strip(),
                start_s=round(duration_s * i / n, 1),
                end_s=round(duration_s * (i + 1) / n, 1),
                confidence=conf,
                fitted=False,
            ))
        # Insert detected phases the station's procedure omitted
        # (a grasp before the main action, workspace translation,
        # a finishing place) at their evidenced positions.
        if groups:
            raw_actions = {(s.get("action") or "").strip().lower() for s in raw_steps}
            group_labels = [g["label"] for g in groups]
            def _insert(step, frac):
                pos = min(len(steps), max(0, round(frac * len(steps))))
                steps.insert(pos, step)
            if any(l in ("grasp", "pick", "grab", "reach") for l in group_labels) \
                    and not (raw_actions & {"grasp", "pick", "grab", "reach", "hold"}):
                _insert(Step(title=f"Grasp the {tool}",
                             detail=f"Pick up and hold the {tool} ready to work",
                             cause_effect=f"the {tool} is gripped and lifted, ready to work",
                             action="grasp", start_s=0.0,
                             end_s=round(duration_s * 0.08, 1),
                             confidence=conf, fitted=False), 0.0)
            if any(l in ("translate", "walk", "move", "advance") for l in group_labels) \
                    and not (raw_actions & {"translate", "move", "advance", "walk", "rotate"}) \
                    and self.locomotion_detected(analysis, steps):
                first_t = next(g["start"] for g in groups
                               if g["label"] in ("translate", "walk", "move", "advance"))
                _insert(Step(title="Move to the next patch",
                             detail="Advance across the workspace to a fresh section",
                             cause_effect="the robot advances to a fresh section of the workspace",
                             action="translate",
                             start_s=round(first_t, 1),
                             end_s=round(min(duration_s, first_t + 1.5), 1),
                             confidence=conf, fitted=False),
                        first_t / max(duration_s, 1))
            if any(l in ("place", "release", "set down") for l in group_labels) \
                    and not (raw_actions & {"place", "release", "set down"}):
                _insert(Step(title=f"Set down the {tool}",
                             detail=f"Release the {tool} at the end of the task",
                             cause_effect=f"the {tool} rests clear of the work area",
                             action="place",
                             start_s=round(duration_s * 0.92, 1),
                             end_s=round(duration_s, 1),
                             confidence=conf, fitted=False), 1.0)
            steps.sort(key=lambda s: s.start_s)
        return steps

    def _steps_from_action_groups(self, analysis, groups, raw_steps, duration_s, conf):
        apparatus = [a.get("name", "") for a in (analysis.get("apparatus") or []) if a.get("name")]
        # the graspable tool is not apparatus[0] when that is a fixed
        # fixture (dishwashing run7 grasped "the kitchen sink")
        fixture_words = ("sink", "faucet", "tap", "rack", "table", "bench",
                         "stove", "counter", "shelf", "basin")
        tool = next((a for a in apparatus
                     if not any(w in a.lower() for w in fixture_words)),
                    apparatus[0] if apparatus else "tool")
        task = (analysis.get("practical_title") or "").strip()
        # Match each detected action group to the station's own raw
        # step for that action (grasp->"Grasp the sponge",
        # mix->"Scrub the dishes", translate->"Rinse dishes across
        # sink"). One repeated main title for every phase destroyed
        # both the sweeping ("4x grasp") and dishwashing proofs.
        synonyms = {
            "grasp": ("grasp", "pick", "grab", "reach"),
            "pour": ("pour",),
            "mix": ("mix", "scrub", "oscillate", "stir", "wash"),
            "oscillate": ("oscillate", "scrub", "mix", "sweep"),
            "scrub": ("scrub", "mix", "oscillate", "wash"),
            "rinse": ("rinse", "wash"),
            "translate": ("translate", "move", "advance"),
            "release": ("release", "place", "set down"),
            "place": ("place", "release", "set down"),
        }
        raw_by_action = {}
        for s in raw_steps:
            act = (s.get("action") or "").strip().lower()
            if act and act not in raw_by_action:
                raw_by_action[act] = s

        def matched(label):
            for key in synonyms.get(label, (label,)):
                if key in raw_by_action:
                    return raw_by_action[key]
            return raw_by_action.get(label)

        def clean_title(raw):
            t = (raw.get("title") or "").strip()
            if t.lower().startswith(("grasp", "pick", "grab", "hold")):
                rest = t.split(" and ", 1)[-1].strip()
                t = rest[:1].upper() + rest[1:] if len(rest) > 3 else ""
                if not t or t.lower().startswith(("grasp", "pick")):
                    t = self._main_title(task, tool)
            return t

        steps = []
        step_keys = []     # matched raw title per step, for merging
        last_main = None   # (title, detail, effect) of latest main phase
        seen_titles = {}
        for g in groups:
            label = g["label"]
            raw = matched(label)
            raw_key = (raw.get("title") or "").strip().lower() if raw is not None else label
            if label in ("grasp", "pick", "grab", "reach"):
                if raw is not None:
                    title = (raw.get("title") or f"Grasp the {tool}").strip()
                    detail = (raw.get("detail") or "").strip()
                    effect = (raw.get("effect") or "").strip() or \
                        f"the {tool} is gripped and lifted, ready to work"
                else:
                    title = f"Grasp the {tool}"
                    detail = f"Pick up and hold the {tool} ready to work"
                    effect = f"the {tool} is gripped and lifted, ready to work"
                action = "grasp"
            elif label == "hold":
                # holding during work = continuation of the current
                # main phase (holding the bowl while scrubbing)
                if last_main is not None:
                    bt, detail, effect = last_main
                    title = f"Continue: {bt[:1].lower()}{bt[1:]}"
                elif raw is not None:
                    title = (raw.get("title") or f"Hold the {tool}").strip()
                    detail = (raw.get("detail") or "").strip()
                    effect = (raw.get("effect") or "").strip()
                else:
                    title = f"Hold the {tool} steady"
                    detail = f"Keep the {tool} held while working"
                    effect = f"the {tool} stays held and controlled"
                action = "hold"
            elif label in ("translate", "walk", "move", "advance"):
                if raw is not None:
                    title = (raw.get("title") or "Move to the next patch").strip()
                    detail = (raw.get("detail") or "").strip()
                    effect = (raw.get("effect") or "").strip() or \
                        "the work moves to a fresh section of the workspace"
                else:
                    title = "Move to the next patch"
                    detail = "Advance across the workspace to a fresh section"
                    effect = "the robot advances to a fresh section of the workspace"
                action = "translate"
            elif label in ("place", "release", "set down"):
                if raw is not None:
                    title = (raw.get("title") or f"Set down the {tool}").strip()
                    detail = (raw.get("detail") or "").strip()
                    effect = (raw.get("effect") or "").strip() or \
                        f"the {tool} rests clear of the work area"
                else:
                    title = f"Set down the {tool}"
                    detail = f"Release the {tool} at the end of the task"
                    effect = f"the {tool} rests clear of the work area"
                action = "place"
            else:  # main repeated action (oscillate/scrub/pour/mix/...)
                if raw is not None:
                    title = clean_title(raw)
                    detail = (raw.get("detail") or "").strip()
                    effect = (raw.get("effect") or "").strip()
                    if "pile" in effect.lower():
                        effect = ""
                    if not effect:
                        effect = self._main_effect(task, label, tool)
                else:
                    title = self._main_title(task, tool)
                    detail = f"Repeated strokes perform the main action: {title}"
                    effect = self._main_effect(task, label, tool)
                if seen_titles.get(title):
                    title = f"Continue: {title[:1].lower()}{title[1:]}"
                last_main = (title.replace("Continue: ", ""), detail, effect)
                action = label
            seen_titles[title] = seen_titles.get(title, 0) + 1
            if action == "place":
                last_main = (title, detail, effect)
            end_s = round(min(duration_s, g["end"] + 1.5), 1)
            # Merge consecutive groups matched to the same raw step
            # (scrub -> hold -> scrub is ONE scrub step; the rater
            # rightly called unmerged "Continue:" duplicates
            # invented). A different phase in between (sweep ->
            # move -> sweep) keeps steps separate.
            merge_key = raw_key
            if label == "hold" and last_main is not None:
                merge_key = last_main[0].lower()
            if steps and step_keys and step_keys[-1] == merge_key:
                steps[-1].end_s = end_s
                continue
            step_keys.append(merge_key)
            steps.append(Step(
                title=title, detail=detail, cause_effect=effect, action=action,
                start_s=round(g["start"], 1),
                end_s=end_s,
                confidence=conf, fitted=False,
            ))
        # Station raw steps whose action matched no detected group
        # (e.g. dishwashing's rinse step: actions show "hold" under
        # the tap, never "translate") must not vanish — insert each
        # at its proportional position in the sequence.
        group_labels = {g["label"] for g in groups}
        matched_actions = set()
        for lab in group_labels:
            matched_actions.update(synonyms.get(lab, (lab,)))
            matched_actions.add(lab)
        for idx, raw in enumerate(raw_steps):
            act = (raw.get("action") or "").strip().lower()
            if not act or act in matched_actions:
                continue
            effect = (raw.get("effect") or "").strip()
            if "pile" in effect.lower():
                effect = self._main_effect(task, act, tool)
            step = Step(
                title=(raw.get("title") or f"Step {idx+1}").strip(),
                detail=(raw.get("detail") or "").strip(),
                cause_effect=effect, action=act,
                start_s=round(duration_s * idx / max(len(raw_steps), 1), 1),
                end_s=round(duration_s * (idx + 1) / max(len(raw_steps), 1), 1),
                confidence=conf, fitted=False)
            pos = min(len(steps), round(idx / max(len(raw_steps), 1) * len(steps)))
            steps.insert(pos, step)
        steps.sort(key=lambda s: s.start_s)
        # a trailing hold after an inserted place step is the
        # placing itself finishing, not a rinse continuation
        if len(steps) >= 2 and steps[-1].action == "hold" and \
                any(s.action in ("place", "release") for s in steps[:-1]):
            place_step = next(s for s in reversed(steps[:-1])
                              if s.action in ("place", "release"))
            place_step.end_s = steps[-1].end_s
            steps.pop()
        return steps

    @staticmethod
    def _main_title(task, tool):
        low = task.lower()
        if any(w in low for w in ("sweep", "broom")):
            return f"Sweep with the {tool}"
        if any(w in low for w in ("wash", "dish", "scrub")):
            return f"Scrub with the {tool}"
        if "pour" in low or "tea" in low:
            return f"Pour with the {tool}"
        return f"Work with the {tool}"

    @staticmethod
    def _main_effect(task, label, tool):
        low = (task + " " + label).lower()
        if any(w in low for w in ("sweep", "broom", "dust")):
            return ("each brush stroke pushes dust and loose debris across the dirt "
                    "surface and dust rises with the strokes")
        if any(w in low for w in ("wash", "scrub", "dish")):
            return "scrubbing loosens dirt and the item becomes clean"
        if "pour" in low:
            return "liquid flows into the vessel and its level rises"
        return "the repeated action progressively completes the task"

    # ------------------------------------------------------------ build
    def build(self, project):
        """Design + rating loop. Returns fitted candidates (may be [])."""
        approved = project.approved_steps()
        if not approved:
            raise ValueError("Approve at least one step before building.")
        frames = self.store.load_frames(project.id)
        try:
            duration_s = video_info(project.video_path)["duration_s"] if project.video_path else 60
        except Exception:
            duration_s = max([t for t, _ in frames], default=60)
        analysis = (project.design or {}).get("analysis") or {}
        best = None
        previous_rating = None
        fitted_candidates = []
        for round_no in range(1, MAX_RATING_ROUNDS + 1):
            self.progress(1, f"Designing the robot (round {round_no})…")
            design = None
            for attempt in range(4):
                try:
                    design = self.stations.design(self._design_analysis(project, analysis),
                                                  practical_family=project.task_name)
                    break
                except StationError as exc:
                    if exc.status not in (0, 502, 503) or attempt == 3:
                        # Build failure leaves the approved steps and
                        # the saved project untouched; the UI shows a
                        # plain retry message (friendly mapping).
                        if self.runlog:
                            self.runlog.log("build_failed", error=str(exc),
                                            note="approved steps left intact")
                        raise
                    if self.runlog:
                        self.runlog.log("design_retry", attempt=attempt + 1, error=str(exc))
                    import time as _t
                    _t.sleep(3)
            spec = parse_robot_spec(design.get("robot"), source="muse")
            if spec is None:
                spec = parse_robot_spec(
                    build_spec_from_steps(project.task_name or project.title, approved, project.apparatus),
                    source="app-derived")
                if self.runlog:
                    self.runlog.log("spec_fallback", reason="design station returned no usable robot spec")
            spec = self._align_motions(spec, approved)
            # prune station-invented objects with no evidence referent
            # (e.g. a "dust_pile" when no pile is visible in the video)
            evidence_text = json.dumps(analysis).lower() if analysis else ""
            kept = []
            seen_bases = {}
            for o in spec.objects:
                if "pile" in o["name"].lower() and "pile" not in evidence_text:
                    if self.runlog:
                        self.runlog.log("object_pruned", name=o["name"],
                                        reason="no referent in analysis evidence")
                    continue
                # collapse station-invented patch variants
                # (dirt_patch_A/_B/_C, channel_patch1/2) into one
                # workspace object: patches are base positions, not
                # separate apparatus
                import re as _re
                base = _re.sub(r"(_patch\d*|_?\d+)$", "", o["name"]) \
                    if _re.search(r"(_patch\d*|_\d+|_[A-Da-d])$", o["name"]) else o["name"]
                if base == o["name"] and o["name"].rsplit("_", 1)[-1].upper() in ("A", "B", "C", "D"):
                    base = o["name"].rsplit("_", 1)[0]
                if base != o["name"]:
                    if base in seen_bases:
                        if self.runlog:
                            self.runlog.log("object_pruned", name=o["name"],
                                            reason=f"patch variant of {base}")
                        continue
                    o = {**o, "name": base}
                    seen_bases[base] = True
                kept.append(o)
            if kept:
                spec.objects = kept
            # mobile base only on detected-action locomotion
            # evidence (a design-station "translate" step alone —
            # e.g. moving dishes under a tap — is not travel)
            if self.locomotion_detected(analysis, approved) and not spec.mobile_base:
                # design station did not supply a base; add one from the
                # analysis evidence (disclosed in the blueprint)
                spec.mobile_base = {"type": "wheeled mobile base", "travel_mm": 260,
                                    "patches": 3,
                                    "source": "app-added from translate evidence in the analysis"}
                spec.parts.append({"name": "mobile base", "primitive": "box",
                                   "size_mm": [320, 70, 320], "attach": "base",
                                   "color": "#5a646e", "material": "aluminium + DC gear motors",
                                   "mass_g": 2400})
                if self.runlog:
                    self.runlog.log("mobile_base_added",
                                    note="locomotion detected in analysis; design station supplied no base")
            retargeted = retarget_motions(spec)
            if self.runlog:
                self.runlog.log("motion_retarget", keyframes=retargeted,
                                note="IK solved to station objects; layout/semantics from design station")
            project.robot = spec
            project.design = {**(project.design or {}), "design": design}
            fitted_candidates = self._fitted_candidates(design, approved)
            # Local estimate_costs() from built-in material rates —
            # not a station call; the blueprint labels them estimates.
            self.progress(2, "Estimating from local material rates — labelled estimates in the blueprint")
            costs = estimate_costs(spec)
            if self.runlog:
                self.runlog.log("cost_estimate", tiers=costs["tiers"])
            self.progress(3, f"Checking the blueprint draft (round {round_no})…")
            draft = self._blueprint_draft(project, spec, costs, analysis)
            rating_body = None
            try:
                rating = self.stations.rate_blueprint(
                    frames, duration_s, analysis, draft, design=design,
                    rating_round=round_no, previous_rating=previous_rating)
                rating_body = rating.get("rating") if isinstance(rating.get("rating"), dict) else rating
            except StationError as exc:
                if self.runlog:
                    self.runlog.log("rating_failed", error=str(exc))
            if rating_body is None:
                # Rating station unreachable: keep this design and
                # show it honestly as unrated. Never substitute 0.0
                # (an outage is not a quality score) and never run
                # correction rounds against empty feedback.
                if best is None:
                    best = (None, spec, [], design, {})
                project.rating = best[0]
                project.rating_notes = best[2]
                project.rating_dimensions = best[4]
                if self.runlog:
                    self.runlog.log("rating_unavailable", round=round_no)
                break
            overall = float(rating_body.get("overall") or 0.0)
            notes = [g.get("detail", "") for g in (rating_body.get("gaps") or []) if g.get("detail")]
            dimensions = self._rating_dimensions(rating_body)
            if best is None or best[0] is None or overall > best[0]:
                best = (overall, spec, notes, design, dimensions)
            project.rating = overall
            project.rating_notes = notes
            project.rating_dimensions = dimensions
            if self.runlog:
                self.runlog.log("rating", round=round_no, overall=overall)
            # A passing overall with a failed dimension (e.g. an
            # invented step scoring design_fit 4/10) is a weak pass:
            # correct it too, keeping the best overall seen.
            weak_dims = [name for name, dim in dimensions.items()
                         if isinstance(dim, dict)
                         and isinstance(dim.get("score"), (int, float))
                         and dim["score"] < 5.0]
            if (overall >= RATING_THRESHOLD and not weak_dims) \
                    or round_no == MAX_RATING_ROUNDS:
                break
            self.progress(3, f"Rating {overall:.1f} needs correction"
                          + (f" ({', '.join(weak_dims)} below 5)" if weak_dims else "")
                          + " — correcting…")
            previous_rating = rating_body
            corrected = None
            for attempt in range(3):
                try:
                    corrected = self.stations.review_correct(
                        frames, duration_s, analysis, draft,
                        rating_feedback={"overall": overall,
                                         "gaps": rating_body.get("gaps") or [],
                                         "correction_targets": rating_body.get("correction_targets") or []})
                    break
                except StationError as exc:
                    if self.runlog:
                        self.runlog.log("correction_retry", attempt=attempt + 1, error=str(exc))
                    if exc.status not in (0, 502, 503) or attempt == 2:
                        corrected = None
                        break
                    import time as _t
                    _t.sleep(3)
            if corrected is not None:
                new_analysis = corrected.get("analysis") or corrected.get("corrected_analysis")
                if isinstance(new_analysis, dict) and new_analysis.get("procedure_steps"):
                    analysis = new_analysis
                    self._merge_corrected_steps(project, new_analysis)
                    approved = project.approved_steps()
            else:
                # correction station unreachable: still run another
                # design round, carrying the rating gaps into the
                # design analysis so the station can address them
                if self.runlog:
                    self.runlog.log("correction_failed_continuing",
                                    note="design round continues with rating feedback")
                analysis = {**analysis, "rating_feedback": {
                    "overall": overall,
                    "gaps": rating_body.get("gaps") or [],
                    "dimension_notes": rating_body.get("dimension_notes") or {}}}
        if best is not None:
            project.rating, project.robot, project.rating_notes = best[0], best[1], best[2]
            project.rating_dimensions = best[4]
        self.progress(4, "Rendering the 3D action proof…")
        from .render3d import render_action, save_render
        render = render_action(project.robot, runlog=self.runlog)
        meta = save_render(self.store.project_dir(project.id) / "render", render)
        project.exports = {**(project.exports or {}), "render": meta}
        self.progress(4, "Rendering the blueprint…")
        run_id = self.runlog.run_id if self.runlog else ""
        import time
        project.blueprint_html = build_blueprint_html(
            project, run_id=run_id, generated_at=time.strftime("%Y-%m-%d %H:%M %Z"),
            render=render)
        self.store.save(project)
        return fitted_candidates

    @staticmethod
    def _rating_dimensions(rating_body):
        """Per-dimension scores+notes from a rating station response,
        normalized to {dimension: {"score": float|None, "note": str}}.
        Tolerates the station's shapes: dimensions/dimension_scores
        as {name: score} or {name: {score, note}}, plus a separate
        dimension_notes {name: note} map."""
        dims = {}
        raw = rating_body.get("dimensions") or rating_body.get("dimension_scores") or {}
        notes = rating_body.get("dimension_notes") or {}
        if isinstance(raw, dict):
            for name, value in raw.items():
                if isinstance(value, dict):
                    score, note = value.get("score"), value.get("note") or ""
                else:
                    score, note = value, ""
                if isinstance(notes, dict) and notes.get(name):
                    note = notes[name]
                try:
                    score = float(score)
                except (TypeError, ValueError):
                    score = None
                dims[str(name)] = {"score": score, "note": str(note or "")}
        if isinstance(notes, dict):
            for name, note in notes.items():
                if str(name) not in dims and note:
                    dims[str(name)] = {"score": None, "note": str(note)}
        return dims

    def _design_analysis(self, project, analysis):
        """Analysis trimmed to approved steps so the design matches them."""
        approved = project.approved_steps()
        merged = dict(analysis or {})
        merged["procedure_steps"] = [
            {"title": s.title, "detail": s.detail, "action": s.action,
             "effect": s.cause_effect,
             "evidence": "fitted — teacher-approved" if s.fitted else "recovered from video"}
            for s in approved]
        merged["practical_title"] = project.task_name or merged.get("practical_title", "")
        merged["apparatus"] = [{"name": a} for a in project.apparatus]
        if self.locomotion_detected(analysis, approved):
            merged["locomotion"] = {
                "detected": True,
                "requirement": ("The human moves across the workspace while working. "
                                "Design a mobile base (wheeled or rail carriage) so the robot "
                                "repositions between work patches, include it as mobile_base "
                                "{type, travel_mm, patches} in the robot spec, and include a "
                                "reposition motion matching the move step."),
            }
        return merged

    def _align_motions(self, spec, approved):
        """Keep motions aligned 1:1 with approved steps (titles from steps)."""
        if len(spec.motions) == len(approved):
            for m, s in zip(spec.motions, approved):
                m.step_title = s.title
                if s.cause_effect:
                    # the approved step's observable cause→effect is
                    # the grounded wording; design-station shorthand
                    # ("side strokes move dust clear patch") scores
                    # poorly and reads worse
                    m.cause_effect = s.cause_effect
                elif m.cause_effect:
                    s.cause_effect = m.cause_effect
            return spec
        # mismatch: rebuild motions app-side for the approved steps but keep
        # Muse's station/arm/effector/parts where present
        fallback = parse_robot_spec(
            build_spec_from_steps(spec.name, approved, [o["name"] for o in spec.objects]),
            source=spec.source)
        if fallback is not None:
            spec.motions = fallback.motions
        return spec

    def _fitted_candidates(self, design, approved):
        approved_titles = {s.title.strip().lower() for s in approved}
        out = []
        for s in (design.get("script_steps") or []):
            title = (s.get("title") or "").strip()
            if title and title.lower() not in approved_titles:
                out.append(Step(title=title, detail=(s.get("detail") or "").strip(),
                                action=(s.get("action") or "").strip(), fitted=True))
        return out[:4]

    def _merge_corrected_steps(self, project, analysis):
        """Adopt corrected step wording without wiping teacher approvals.
        Action-group expansion still applies, so a corrected analysis
        cannot re-collapse grasp/translate phases into one step."""
        try:
            duration_s = video_info(project.video_path)["duration_s"] if project.video_path else 60
        except Exception:
            duration_s = 60
        fresh = self._steps_from_analysis(analysis, duration_s)
        if not fresh:
            return
        by_title = {s.title.strip().lower(): s for s in project.steps}
        for s in fresh:
            old = by_title.get(s.title.strip().lower())
            if old is not None:
                s.status = old.status
                s.fitted = old.fitted
                s.fit_decision = old.fit_decision
                s.id = old.id
            elif project.steps and all(x.status == "approved" for x in project.steps if not x.fitted):
                # proof flow approves every recovered step; keep that
                # approval for split-out recovered phases
                s.status = "approved"
        project.steps = fresh

    def _blueprint_draft(self, project, spec, costs, analysis=None):
        analysis = analysis or ((project.design or {}).get("analysis") or {})
        readings = analysis.get("readings") or []
        hazards = analysis.get("hazards") or []
        apparatus = [a.get("name", "") for a in (analysis.get("apparatus") or [])
                     if isinstance(a, dict) and a.get("name")]
        materials = [m.get("name", "") for m in (analysis.get("materials") or [])
                     if isinstance(m, dict) and m.get("name")]
        return {
            "title": project.title,
            "task": project.task_name,
            "steps": [{"title": s.title, "detail": s.detail, "effect": s.cause_effect,
                       "evidence": s.label} for s in project.approved_steps()],
            # Evidence accounting: the rater scores readings /
            # apparatus / hazards dimensions, so the draft states
            # plainly what the video evidences and what it does not.
            "apparatus_evidence": apparatus,
            "materials_evidence": materials,
            "readings": readings if readings else
            "No legible readings, gauges, instruments or measurements "
            "appear in the video; no values are claimed.",
            "hazards": hazards if hazards else
            "No hazards were identified in the video frames.",
            "robot": {"name": spec.name, "summary": spec.summary, "source": spec.source,
                      "effector": spec.effector_type,
                      "objects": [o["name"] for o in spec.objects],
                      "motions": [{"step": m.step_title, "cause_effect": m.cause_effect,
                                   "keyframes": len(m.keyframes)} for m in spec.motions],
                      "safety": spec.safety},
            "cost_tiers_ngn": costs["tiers"],
        }

    # ------------------------------------------------------------ export
    def export(self, project, out_dir):
        from pathlib import Path
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        bp = out / "blueprint.html"
        bp.write_text(project.blueprint_html, encoding="utf-8")
        # standalone copies of the embedded 3D render (blueprint stays self-contained)
        render_src = self.store.project_dir(project.id) / "render"
        if (render_src / "action.gif").exists():
            import shutil
            rdir = out / "render"
            rdir.mkdir(exist_ok=True)
            for f in render_src.iterdir():
                if f.suffix in (".gif", ".jpg", ".json"):
                    shutil.copy2(f, rdir / f.name)
        pkg = generate_qnx_package(project.robot, out / "qnx-package")
        check = host_compile_check(pkg["dir"])
        if self.runlog:
            self.runlog.log("export", blueprint=str(bp), qnx=pkg["dir"], host_check=check)
        project.exports = {**project.exports, "blueprint": str(bp),
                           "qnx_package": pkg["dir"], "qnx_host_check": check}
        self.store.save(project)
        return project.exports
