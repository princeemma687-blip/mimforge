# About Mimforge

Mimforge is a teaching-machine studio for school science
practicals. A teacher adds a video of a practical, or picks one
from the library, and the app builds a lesson, a machine design,
and a blueprint document for it — one self-contained file that
carries everything for the project.

## The library

Seven practicals are built in and work fully offline:

- simple pendulum — determination of g from period and length;
- Hooke's law — spring constant from extension against load;
- principle of moments — unknown mass from a balanced metre rule;
- density and upthrust — relative density of solids and of a
  liquid by weighing in air, water and the liquid;
- refraction through a glass block — refractive index from pin
  sighting;
- acid–base titration — concentration from concordant titres;
- electrolysis of copper(II) sulfate — cathode gain against
  Faraday's law.

## Any other practical

Add a video of any other practical and the app reads it on this
computer first. If it cannot tell the practical, it can send
sampled frames for online analysis (see below), identify a known
practical, or build a generated one. A generated practical is
labelled "BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER
TO CONFIRM", and a teacher must confirm it before it is used.

## The AI service

Mimforge uses an AI API service — Muse Spark, reached through
the Meta Model API via the app's own Cloudflare Worker — for
video analysis, correction and blueprint work. What is sent is
limited to sampled still frames from the video, the transcript,
and the app's own draft analysis — never a password, a key, or a
payment detail. Sending anything to the service needs an internet
connection; the library practicals above work fully offline.

The service only ever advises. The local, measured result always
stands: the app checks the service's output with its own
validation, and nothing is applied — no generated practical, no
design, no variation, no polished wording — without the teacher
approving it. The app's spoken lesson voices are generated on
this computer, not by the AI service.

See `TERMS_OF_USE.md` and `PRIVACY_POLICY.md` in this folder for
the full terms and privacy details.

Version 0.0.1.
