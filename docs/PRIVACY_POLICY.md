# Privacy Policy — Mimforge

Last updated: 11 December 2026.

## 1. What this policy covers

This policy describes what Mimforge sends out of the computer it
runs on, and what stays on it. Mimforge uses an AI API service —
Muse Spark, reached through the Meta Model API via the app's own
Cloudflare Worker — for video analysis, correction and blueprint
work. That service is the only outside service the app sends
lesson data to, apart from project sync when you turn it on
(see §4).

## 2. What is sent to the AI service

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
or any account detail. The API key for the AI service is held as
a secret on the app's Cloudflare Worker. It is never stored in
the app and never sent to you or to anyone else.

The app's spoken lesson voices are generated on this computer by
the app's bundled speech tools. They are not produced by the AI
service described here, and no voice data is sent anywhere for
them.

## 3. When something is sent

Sending anything to the AI service needs an internet connection,
and it only happens when the teacher asks for it — by tapping the
button that sends it, or, in a from-video project, by adding the
project video, which is the teacher's consent to send sampled
frames for online analysis if the app cannot tell the practical
on this computer. In a library project, importing a video sends
nothing.

If there is no connection, or the service is not set up or is
switched off, the app says so plainly and the local result
stands — or, for a video the app cannot read on this computer,
it builds nothing. Nothing is sent in the background while the app is
closed.

## 4. What stays on this computer

Your projects, lesson drafts, videos, readings and blueprints
are stored on this computer. The seven library practicals —
simple pendulum, Hooke's law, principle of moments, density and
upthrust, refraction through a glass block, acid–base titration,
and electrolysis of copper(II) sulfate — work fully offline, with
nothing sent anywhere.

If you turn on project sync, the app shares project details as
described below. Sync is off unless you turn it on, and it is
the only other thing that sends anything out of the computer.
Signing in exists only for sync — the app works fully without
it. To sign in, you give the app your email and password once;
they go to Google's sign-in service for this project. Your
password is not stored by the app. What is stored on this
computer is the sign-in itself: your email, your account id, and
the sign-in tokens that prove you are signed in, saved in the
app's data folder so you stay signed in when you reopen the app.
Those tokens are never written into a log or an error message,
and if they stop working the app signs you out and asks you to
sign in again.

What sync sends, when it is on, is the project's title and
which practical it uses. For a practical built from a video,
the practical's definition travels too, so it is not lost
between computers — but the video itself and your files never
travel. Everything sync sends goes to the project's own
database (Google Firestore), into a part of it that belongs
only to your signed-in account, and only you can reach it. A
copy received from sync never overwrites a different practical
on this computer; your local records stay the authority.

## 5. What the AI service does with what it receives

What is sent goes to the app's Cloudflare Worker, which forwards
it to the AI service (Muse Spark via the Meta Model API) and
returns the answer. How the service provider stores or uses what
it receives is governed by the provider's own terms, not by this
policy. Mimforge does not sell or share your data with anyone
else, and it shows no advertising.

## 6. Children and classroom use

Mimforge is a teacher's tool. A teacher should review anything
the app produces — including anything built from a video — before
it is used with learners. Videos of learners should only be
added with the school's normal permission for recording in
class.

## 7. Changes

This policy may change when the app changes. The version in the
app's documents folder is the current one.
