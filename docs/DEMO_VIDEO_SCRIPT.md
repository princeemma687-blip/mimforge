# Demo video script (2 min 50 s, hard cap 3:00)

**Status: SCRIPT READY — video not yet recorded.** Recording needs
the Windows app running on Prince's laptop (installer test first),
plus screen capture. Do not record in this VM and do not fake
footage: every shot below is a real screen or a real sourced clip.

Updated 2026-12-12 for the final build (every-video answer +
teacher-approved fitted-in items, live-verified 12/12 answered
and 20/20 on a blind random-20 check, 0 fails). The story leads with
Prince's centre of gravity — **upload a video, a robot is created,
the robot does what the video did across varied conditions** — and
keeps the QNX control system front and centre. Numbers in the
narration are the measured ones (see `docs/SUBMISSION.md`). The
on-target QNX jitter figure is TBD until the SDP/QEMU session —
record the QNX shot last, after that session lands. If recording
cannot wait for it, use the honest host-verified fallback shot
marked below; never present host footage as QNX running.

**The whole flow lands in the first 90 seconds (0:00–1:30):**
video → answer with fitted-in approval → robot designed →
simulation → g = 9.796 → blueprint.
A judge who watches only the first minute and a half has seen
the entire story; everything after it is a second practical,
the QNX system, and the end card — never the first showing of
the core flow.

| Time | Picture | Narration / on-screen text |
|---|---|---|
| 0:00–0:15 | A Nigerian classroom/lab bench; title card | "Teachers demonstrate. Students watch once — then the apparatus is packed away. Mimforge turns one demonstration video into a robot that can teach it again, safely." |
| 0:15–0:35 | Create project → add a real demonstration video; app identifies the practical (apparatus, motion, narration) | "Upload the video. Mimforge identifies the practical from the apparatus it can see — and works out the cause and effect of each action." |
| 0:35–0:55 | The answer screen: one item the video could not identify is proposed as a fit with its reason; teacher approves it; the blueprint labels it fitted/teacher-approved while the not-identified list stays visible | "What the video cannot identify, Mimforge proposes a fit for — the teacher approves it first, and the blueprint labels it as fitted, never as recovered. Every video gets an answer; none gets an error." |
| 0:55–1:15 | Robot design appears in the blueprint: 3D robot posed doing the task, specification, BOM tiers, wiring | "It designs the machine for that practical — a real robot, posed doing the task — with its full specification, parts list in three budget tiers, and wiring. No design exports until a teacher signs its risk assessment." |
| 1:15–1:35 | Simulation runs; readings table fills; graph draws; **g = 9.796 m/s²**; vary-the-conditions control changes a measurement and the robot re-performs | "It simulates the robot doing what the teacher did, marks it the way WAEC marks — table, graph, slope — and recovers g to within 0.14%. Change the conditions, and the robot does it again at the new measurements." |
| 1:35–1:50 | A second, different practical video (density or optics) → identified, or built from the video as teacher-confirm; flawed run flagged | "Seven practicals are in the library. A practical outside it is built from the video itself, labelled teacher-confirm — nothing unseen is invented, and a flawed run is flagged like an examiner's precaution." |
| 1:50–2:30 | **QNX shot (record last):** QEMU boots QNX 8.0; controller + independent safety-monitor processes; `/dev/mimforge` devctl stop; fault injection latching a stop; timing log with measured jitter. **On-screen caption for the whole shot (G-8): "HOST-VERIFIED — ON-TARGET QEMU RUN PENDING"** until the session lands, then the measured numbers in the same position. | "The machine itself runs on QNX. A controller process does the work; an independent safety monitor — native message passing, heartbeat pulses — holds the speed cap and the stop authority. Kill the controller mid-motion and the monitor latches the stop. Deterministic timing, proven on target." (The "proven on target" line only when the real QEMU run is shown; with the fallback below, say the fallback line verbatim instead.) |
| 2:30–2:50 | One exported HTML blueprint opened on a low-end PC; E-stop pressed → monitored stop; end card with repo URL + blueprint URL **[PLACEHOLDER — hosting choice is Prince's; do not publish a blueprint URL until he chooses one]** | "One demonstration. A verified teaching machine. One blueprint file any school computer can open. Mimforge Studio designs the machine; QNX runs it. Open source — link below." |

**Honest fallback for the 1:50–2:30 shot** (only if the SDP/QEMU
session has not landed by recording day): show the host fault-
injection run (`cd qnx && make test` — 220 checks, 0 failures;
controller killed mid-motion latching `CONTROLLER_LOST`) with
the same on-screen caption — "HOST-VERIFIED — ON-TARGET QEMU
RUN PENDING" — and say
exactly: "The QNX control system is host-verified today — 220
checks including fault injection between two real processes; the
on-target QEMU run is the pending evidence step." Do not show a
QEMU boot that did not happen.

## Recording checklist (Prince's laptop)

- [ ] Installer test passed first (fresh CI run of the final
      code — the 2026-12-08 artifact predates the final waves;
      one download, ~786 MB, check data balance first)
- [ ] Demo project open; simulation run completed (g = 9.796 on screen)
- [ ] Fitted-in clip ready (a video with one item the app
      cannot identify, so the approve-a-fit shot is real)
- [ ] Second-practical clip ready (density/optics recorded evidence)
- [ ] QNX shot recorded after the SDP/QEMU session, or the honest
      host-verified fallback used verbatim
- [ ] Screen capture at 1080p, app window only, no desktop clutter
- [ ] Voiceover recorded clean (or captioned text if no mic)
- [ ] Final cut ≤ 2:55 (leave 5 s margin under the 3:00 cap)
- [ ] Uploaded as **public** YouTube video; link added to
      `docs/SUBMISSION.md` and the Devpost entry
