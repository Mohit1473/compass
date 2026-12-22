# Putting Compass online

## Render (free, no card)

Live at [compass-y753.onrender.com](https://compass-y753.onrender.com).

Render deploys straight from this GitHub repository using [`render.yaml`](../render.yaml):
the build downloads PTV's Metro and V/Line timetable and the ABS suburb list, and API keys
are entered in Render's dashboard, never stored in the repository.

1. Sign up at render.com with your GitHub account (the free Hobby workspace needs no card).
2. **New → Blueprint**, connect the `compass` repository, and Render reads `render.yaml`.
3. Render asks for the three secret values; paste each from your own `.env` file:
   - `GROQ_API_KEY` (the main AI)
   - `GEMINI_API_KEY` (the backup AI)
   - `TRANSPORT_VIC_API_KEY` (live delays and alerts; can be left empty)
4. **Apply**. The first build takes several minutes (it downloads about 200 MB), then the
   site is live at `https://compass-xxxx.onrender.com` (Render shows the address).

Every push to `main` redeploys automatically, which also refreshes the timetable. PTV
publishes a new timetable weekly; **Manual Deploy → Deploy latest commit** rebuilds it
without a code change.

**What to expect on the free plan:** the service sleeps after 15 minutes without
visitors and takes about a minute to wake; it has 512 MB of memory and a tenth of a CPU,
so answers take a few seconds longer than on a laptop. There's no delay history on the
server (the collector runs on a PC), so on-time odds say there isn't enough history yet.

The free AI tiers are shared by every visitor: each person may ask 12 questions per
10 minutes, the AI answers at most 2 questions a minute overall, and past that the
rule-based reader answers straight from the timetable.

## Hugging Face Spaces (needs PRO)

Since 2026, Docker Spaces need a paid Hugging Face plan; only static Spaces are free.
With PRO, upload the two files in [`deploy/huggingface/`](../deploy/huggingface/) to a new
Docker Space and add the same three secrets under **Settings → Variables and secrets**.
