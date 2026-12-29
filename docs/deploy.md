# Putting Compass online

## Render (free, no card)

Live at [compass-y753.onrender.com](https://compass-y753.onrender.com).

Render deploys straight from this GitHub repository using [`render.yaml`](../render.yaml):
the build downloads PTV's Metro, V/Line and tram timetable (the ABS suburb list and the Day
out places are saved in the repository, so the build never waits on those services), and
API keys are entered in Render's dashboard, never stored in the repository.

1. Sign up at render.com with your GitHub account (the free Hobby workspace needs no card).
2. **New → Blueprint**, connect the `compass` repository, and Render reads `render.yaml`.
3. Render asks for the three secret values; paste each from your own `.env` file:
   - `GROQ_API_KEY` (the main AI)
   - `GEMINI_API_KEY` (the backup AI)
   - `TRANSPORT_VIC_API_KEY` (live delays and alerts; can be left empty)
4. **Apply**. The first build takes several minutes (it downloads about 200 MB), then the
   site is live at `https://compass-xxxx.onrender.com` (Render shows the address).

Every push to `main` redeploys automatically, which also refreshes the timetable. PTV
publishes a new timetable weekly and Compass keeps six weeks of it, so
[`refresh-timetable.yml`](../.github/workflows/refresh-timetable.yml) redeploys it every
Thursday. It needs the service's deploy hook (Render: **Settings → Deploy Hook**) saved in
GitHub as the secret `RENDER_DEPLOY_HOOK` (**Settings → Secrets and variables → Actions**).
GitHub pauses scheduled jobs after 60 days without activity in the repository; turn it
back on in the **Actions** tab, or use Render's **Manual Deploy → Deploy latest commit**.

**What to expect on the free plan:** the service sleeps after 15 minutes without
visitors and takes about a minute to wake; it has 512 MB of memory and a tenth of a CPU,
so answers take a few seconds longer than on a laptop. There's no delay history on the
server (the collector runs on a PC), so on-time odds say there isn't enough history yet.

The free AI tiers are shared by every visitor: each person may ask 12 questions per
10 minutes, the AI answers at most 2 questions a minute overall, and past that the
rule-based reader answers straight from the timetable.
