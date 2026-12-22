# Deploying Compass on Hugging Face Spaces

Free, no card needed. The Space holds two files from [`deploy/huggingface/`](../deploy/huggingface/):
the Dockerfile pulls this repository from GitHub and builds the timetable from PTV's
public download, so neither the code nor the 100 MB database is copied by hand.

## Steps

1. Sign in at huggingface.co and choose **New Space**: a name (e.g. `compass`), licence
   Apache 2.0, SDK **Docker** (blank template), hardware **CPU basic (free)**, public.
2. In the new Space, **Files → Add file → Upload files**: upload `Dockerfile` and
   `README.md` from `deploy/huggingface/`, replacing the starter README.
3. **Settings → Variables and secrets → New secret**, one per key (paste each value
   into the form, never into code or chat):
   - `GROQ_API_KEY` (the main AI)
   - `GEMINI_API_KEY` (the backup AI)
   - `TRANSPORT_VIC_API_KEY` (live delays and alerts; optional)
4. The Space builds (a few minutes: it downloads the timetable) and starts. Its public
   address is `https://<username>-compass.hf.space`.

## Keeping it fresh

The timetable is built when the image builds. PTV publishes a new one weekly and each
covers a few months, so rebuild now and then: **Settings → Factory reboot**.

## What runs where

- No delay history on the Space: the collector runs on a PC, so on-time odds say
  there isn't enough history yet. Everything else works.
- The free AI tiers are shared by every visitor: each person may ask 12 questions per
  10 minutes, the AI answers at most 2 questions a minute overall, and past that the
  rule-based reader answers from the timetable and says so.
- Free Spaces sleep after a while without visitors; the first visit after that takes a
  minute or two while the Space wakes up.
