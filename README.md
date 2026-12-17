# SheeshifyClipz

A dark, premium, GPU-accelerated desktop clipper for GTA 6 and gaming streams. Paste a YouTube video, YouTube live
or Twitch VOD link; it downloads, transcribes (English / Hinglish), finds the best moments, lays them out for 9:16
(facecam + gameplay), burns animated captions and a hook title, and exports everything into one tidy folder per video.

## Start

```
setup.bat            # once: Python env, UI build, desktop shell
SheeshifyClipz.bat   # launch the app
```

Needs: Windows 10/11, Python 3.12, Node 20+, FFmpeg and Deno on PATH
(`winget install Gyan.FFmpeg DenoLand.Deno`), an NVIDIA GPU for fast transcription and NVENC encoding (CPU works too).

## How it works

1. **Paste a link** on Projects. Choose caption language and *Review setup first* or *Full auto*.
2. **Setup** (once per video, editable any time; **Custom details** adds your own text to the end of every title and
   description, optionally on every new video): the video downloads while you work. The facecam is auto-detected;
   draw/adjust the facecam and gameplay rectangles on a real frame, pick a layout, caption style, hook, extras, clip
   count/length and the AI picker. A live 9:16 preview mirrors the render; **Exact** renders the true frame.
   **Overlays:** add PNGs (logo, frame, sticker), drag and resize them on the preview, set opacity and whether they
   sit above or below the captions.
3. **Find clips** (default **Gameplay only**: it checks the picture and skips chatting / break screens): audio loudness, on-screen motion, speech density and hype words create candidate moments; if an AI
   provider is configured it reads the transcript around each one, picks exact start/end sentences, scores it and writes
   title / hook / description / hashtags. Without a key it falls back to local scoring.
4. **Edit**: trim, retitle, fix caption words, give a clip its own layout, re-render one clip or all.
5. **Export**: `Exports/<video title> [id]/`
   - `clips/NN_title.mp4` + `.jpg` thumbnail
   - `subtitles/NN_title.srt`
   - `PUBLISH_KIT.md`, `publish_kit.json` (titles, descriptions, hashtags, scores)
   - `source_link.url`, `transcript.txt/json`, `setup.json`
   - `clipshistory/<date_time>/`: earlier versions (with their subtitles and publish kit). **Find new clips** and every
     re-render move the current files there instead of replacing them; they are listed in the **History** tab.
     Only **Delete clip** removes a file for good.

## Projects, storage, personalized campaigns

- Pasting a link you already used says which project (or old folder) it is in, with **Go to project**.
- Each project has a **Storage** tab: source video name / location / size with delete and download-again, then every
  other file it keeps.
- **Personalized** makes campaign clips (DJ Tunez, 310babii) that follow each brief. A vision model (NVIDIA, Groq or
  OpenRouter key) looks at frames to choose moments and rejects maps, menus, adult venues and other unsafe content.
  The stream audio is muted and the campaign song (kept in `data/songs/`, from the artist's official upload) is
  played over it. A `_silent` copy is saved next to each clip: upload that one and attach the official sound in
  Instagram / TikTok, because both briefs only pay for the platform sound. Opening a clip shows a **live preview**:
  move *Song starts at*, switch songs or type text and it changes at once; save a start point as the song's default;
  pick from 10 AI text ideas. **Render final file** writes the result. Clips and a posting kit land in
  `Exports/Personalized/<campaign>/<video>/`. Watch every clip before posting.

## AI providers

Anthropic, OpenAI, Gemini, OpenRouter, NVIDIA NIM, Groq, DeepSeek, xAI, Mistral, Ollama (local) and any
OpenAI-compatible endpoint. Add keys in **Settings** (stored only in `data/settings.json`, git-ignored), or via the usual
environment variables (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, ...). Each provider has a Test button.

## YouTube Review

1. In your Google Cloud project, enable **YouTube Data API v3** and create an OAuth client of type **Desktop app**. If the Google OAuth app is in Testing, add your Google account under **Audience → Test users**. Download the client JSON.
2. In **Settings → YouTube channel**, select that JSON and click **Continue with Google**. Choose the channel you want to use. SheeshifyClipz connects one channel at a time and protects the sign-in credentials with Windows DPAPI.
3. Open a project with rendered clips and select **YouTube Review**. Play each clip, review its details, and click **Approve** to send it to the upload list.
4. In the sidebar, open **YouTube Uploads**. Select the audience and visibility (Private by default), then click **Upload now** or set the local date and time for an automatic upload. You can cancel or change a schedule before its upload starts.
5. Keep SheeshifyClipz open at the scheduled time. A missed upload starts when you reopen the app. Track progress, retry a failed upload, and open the result in YouTube Studio from **YouTube Uploads**.

## Layout

```
backend/sheeshify/   FastAPI engine: pipeline/ (download, transcribe, signals, highlights, layout, captions, render), llm/
ui/                  React + Vite interface (built into ui/dist, served by the engine)
desktop/             Electron shell (starts the engine, native dark window)
Exports/  data/      your clips / caches (git-ignored)
```

Development: `python -m sheeshify --port 7420` in `backend/` (with `PYTHONPATH=backend`), `npm run dev` in `ui/`,
tests with `python -m pytest backend/tests`.

## Notes

- Captions use libass, which cannot draw colour emoji, so emoji are stripped from on-screen text (titles keep them).
- Live capture records the next N minutes of a live stream, then processes the recording like a VOD.
- Download only content you have the rights to use.

## Status (v0.1)

Verified on a real 35-minute GTA 6 stream (1080p60) on an RTX 4050 laptop: download, facecam auto-detection,
transcription, local highlight scoring, 4 clips rendered with NVENC (about 4 s per 12 s of footage), organised export
folder, full-auto run (link to 3 clips in about 70 s with cached download and transcript), desktop window start/stop,
17 unit tests.

Not yet verified with real data: AI ranking against a live provider (the parsing/validation is unit-tested with a
mocked model), Hinglish on real Hindi audio (the transliteration is unit-tested), live-stream capture, Twitch VODs.
GPU transcription needs the CUDA library `nvidia-cublas-cu12` (about 530 MB, installed by `setup.bat`); without it the
app falls back to CPU automatically.
