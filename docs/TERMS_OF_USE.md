# Terms of Use — Mimforge

Last updated: 11 December 2026.

## 1. What Mimforge is

Mimforge is a teaching-machine studio for school science practicals.
A teacher adds a video of a practical, or picks one from the
library, and the app builds a lesson, a machine design, and a
blueprint document for it. The blueprint is the app's one end
export: a single self-contained file for the project.

## 2. The AI service the app uses

Mimforge uses an AI API service — Muse Spark, reached through the
Meta Model API via the app's own Cloudflare Worker — for video
analysis, correction and blueprint work. The service is used for:

- reading a video of a practical the app cannot identify on its
  own, and identifying the practical or building a generated
  practical from it;
- a second opinion (a double-check) on a step the app has already
  completed on this computer — the local result is always the
  official one;
- answering a question about the practical in the lesson playback
  view;
- suggesting a machine design or a variation of one, from the
  video analysis;
- polishing the wording of a blueprint, only when the teacher
  asks for final touches and approves the result.

The app never uses the AI service for safety logic. Safety checks
are done on this computer, and a step that fails its safety check
is not exported, whatever the service says.

## 3. What is sent to the AI service

Only the following is sent, and only when the teacher asks for it
or adds a video in a from-video project:

- sampled still frames from the video — a few still images taken
  from it, not the whole video;
- the transcript — the words spoken in the video, read on this
  computer first;
- the app's own draft analysis — a structured summary of what the
  app already worked out on this computer, so the service can
  check it;
- for a robot question, the question, the practical, the lesson's
  step titles, and the last verification summary;
- for final touches, the blueprint's prose sections.

It never sends a password, an API key, a payment detail, a name,
or any account detail.

The app's spoken lesson voices are generated on this computer by
the app's bundled speech tools. They are not produced by the AI
service described here.

## 4. Online-only upload; the library works offline

Sending anything to the AI service needs an internet connection.
If there is no connection, or the service is not set up or is
switched off, the app says so plainly and the local result stands
— or, for a video the app cannot read on this computer, it builds
nothing. Nothing is sent without the teacher asking for it, except in a
from-video project, where adding the project video is the
teacher's consent to send sampled frames for online analysis if
the app cannot tell the practical on this computer.

The seven library practicals work fully offline, with no
connection and nothing sent anywhere:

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

## 5. Generated practicals: teacher to confirm

A practical built from a video you add is labelled
"BUILT FROM THIS VIDEO — GENERATED PRACTICAL, TEACHER TO
CONFIRM". A teacher must confirm it before it is used. AI output
can be wrong: the app checks it with its own validation, and the
local, measured result always stands over anything the service
says. Nothing the service suggests is applied without the
teacher — a generated practical, a design, a variation, or
polished blueprint wording is only ever offered, and the teacher
keeps it by approving it or ignores it by not approving it.

Final touches are optional. The local blueprint is complete
without them. If the teacher approves polished wording, the
app shows exactly what changed, word by word and figure by
figure, before anything is written.

## 6. Your responsibilities

You are responsible for checking the practical, the apparatus,
the hazards, the readings and the blueprint before use in a
lesson, and for confirming any generated practical before
teaching with it. Do not use the app, its machine designs, or
its controller code for anything the safety checks have not
passed.

## 7. No warranty

The app and the AI service's output are provided as they are,
with no warranty of any kind. The AI service can be wrong, can
be unavailable, and can refuse a video it cannot read clearly.
When it is unavailable, the app keeps working locally and says
so plainly.

## 8. Changes

These terms may change when the app changes. The version in the
app's documents folder is the current one.
