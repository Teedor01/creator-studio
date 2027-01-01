# Crynux Creator Studio

A personal AI production studio for the Crynux AI Services (Crynux AS) network. Generate images and videos, turn images into videos, keep a gallery and prompt library, and track experiments. The backend is the only component that talks to Crynux, and it holds your API key.

Everything here calls the real Crynux API. There is no simulated generation. The automated tests use a mock Crynux server, which proves the studio's own behaviour but not the live integration. Real image and video generation has **not** been verified yet; see [Test with the real API](#test-with-the-real-api).

## Features

- **Image Studio**: prompt, negative prompt (where the model allows), model picker, social format presets, custom sizes, 1 to 4 images, seed, steps, guidance, reference images for editing.
- **Video Studio** with eight modes: text to video, image to video, first and last frame, keyframes, references (character or style), video editing, character animation or replacement, audio-driven. Modes a model does not list are dimmed; Settings has an experimental switch to unlock them.
- **Convert images to video**: pick any earlier creation as the source image. Before and after view beside the result.
- **My Creations**: visual gallery with filters (All, Images, Videos, Successful, Failed, Experiments), search, detail view with prompt, settings, task ID, download, regenerate.
- **Generation History**: every job with live status, timings and errors, refreshed automatically.
- **Prompt Library**: 20 example prompts across 10 categories; add, edit, duplicate, copy, and link prompts to the media they produced.
- **Experiment tracking**: mark a creation as an experiment and record what you tested, observations, what worked and what failed.
- **Settings**: connection test, model catalog browser, defaults, local usage counters.
- **Real error messages**: every failure shows what failed and why, in the service's own words, with the HTTP status, an instruction and the raw response. The reason is kept in job history. See [When something fails](#when-something-fails).
- **Image input limit**: Crynux accepts image inputs of at most 1,000 bytes. The studio enforces it in the browser and again in the backend, and never resizes anything. See [Image inputs](#image-inputs-the-1000-byte-limit).
- **Persistence**: SQLite database and media files in `data/`; everything survives restarts. Jobs that were running when the backend stopped resume polling on startup.

## Architecture

```
Browser (React + Vite) -> FastAPI backend -> Crynux AS API
                            |- Config and key (environment only)
                            |- Generation service (validation, records)
                            |- Job manager (submit, poll, download, validate)
                            |- Catalog (runtime model discovery)
                            |- Media store + SQLite history
```

Job lifecycle: the request is validated, a record is stored as `pending`, the job manager builds the Crynux payload, submits it (`POST /inference_tasks`), stores the Crynux task ID, polls `GET /inference_tasks/<id>` with backoff, and only when Crynux reports success downloads the result, validates it (image check, or MP4 signature plus ffprobe when installed), saves it, and marks the job `completed`. A job is never completed without a validated file.

Status mapping: Crynux `phase: queued` is Queued; `running`, `validating`, `uploading`, `finalizing` are Processing; `success` plus a validated download is Completed; `failed` is Failed with Crynux's error message.

## Requirements

- Python 3.12 or newer
- Node.js 20 or newer
- A Crynux AS account with an API key and your project's Base URL
- Optional: `ffprobe` (part of FFmpeg) for deeper video validation and duration metadata

## Install

### Windows (PowerShell)

```powershell
cd crynux-creator-studio
copy .env.example .env

cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

cd ..\frontend
npm install
```

### macOS or Linux

```bash
cd crynux-creator-studio
cp .env.example .env

cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cd ../frontend
npm install
```

## Connect your Crynux key (bring your own key)

Crynux Creator Studio is multi-user and **bring your own key**: there is no shared Crynux key, and nobody pays for anybody else's generations. Each person connects **their own** key inside the app.

1. Open the Crynux AS dashboard and copy your **API key** and your project's **Base URL** (`https://api.crynux-as.xyz/api/<endpoint_token>/v1`).
2. Start the app and open it. On first use the **Connect your Crynux account** screen asks for both. Paste them in and press *Connect*. The key is checked against Crynux, then stored **encrypted** (AES-256-GCM) in the database. It is never shown again, never saved in the browser, never written to logs, and never sent through Telegram chat.
3. Replace, test or remove the key any time under **Settings, Crynux connection**.

**Local development shortcut.** If `CRYNUX_API_KEY` and `CRYNUX_BASE_URL` are set in `.env` (and `APP_ENV` is not `production`), they are stored encrypted as the credential of the local development account on startup, so a single-person local setup keeps working without the onboarding screen. They are ignored in production and are never used for anyone else.

See [docs/MULTIUSER-TELEGRAM.md](docs/MULTIUSER-TELEGRAM.md) for sign-in, the Telegram Mini App and bot, security model and deployment requirements.

## Image inputs: the 1,000 byte limit

Crynux accepts image inputs of **at most 1,000 bytes** (not KB, not MB). Real photos and generated images are far larger, so inputs must be tiny. `python scripts/make_tiny_image.py` writes a valid test image that fits.

What the studio does:

- **In the browser**, the real size and real content of a file are checked the moment you select it (the file name and declared type are ignored). An image over the limit is not uploaded and is never sent anywhere. It stays attached with a red border and a message beside it, for example *"This image is 245 KB (250,880 bytes). Crynux allows a maximum of 1,000 bytes. Please choose a smaller image before continuing."* Generate is disabled until you remove it (one click: "Remove and choose another").
- **In the backend**, independently: uploads over the limit are refused (HTTP 413), requests that reference an oversized image are refused (HTTP 422), and the job layer checks the real file again right before building the Crynux payload. Calling the API directly cannot get an oversized image through.
- **Everywhere an image goes to Crynux:** Image Studio reference and edit images, Video Studio source image, first and last frame, keyframes, image references, character image, and the audio-driven image. Images you generated earlier ("From creations", "Make video") obey the same rule, so they will usually be dimmed or refused because generated images are large.
- **Nothing is ever resized, recompressed or converted.** Images are sent byte for byte. If an image is too large, you are told to choose a smaller one.
- Video and audio inputs are not covered by this limit.

The limit lives in one file, `shared/limits.json` (`{"max_image_bytes": 1000}`), read by both the backend and the frontend. To change it, edit that file, restart the backend and rebuild the frontend. Settings shows the current value.

## When something fails

The studio is built so that a failure always tells you what failed and why:

- **Crynux's own message is shown, not replaced.** For example *"Image generation failed: task_config.height (464) must be divisible by 32."*, *"Authentication failed: check your Crynux API configuration. Crynux said: invalid api key (HTTP 401)."*, *"Request timed out: the generation service did not respond in time (no answer within 120 s)."*, *"Model unavailable: the selected model is not currently available. Crynux said: ..."*.
- **Every error says which kind it is:** API error, validation error, network error, timeout, configuration error or internal error, plus the HTTP status, an error code, and the stage (submitting the task, checking task status, running on Crynux, downloading the result).
- **Every error says what to do next** where there is a known remedy, and offers **Try again** and **Copy error details** (message, status, stage, task id, raw response) for sharing.
- **Any error format is handled:** JSON in several shapes, FastAPI-style validation lists, plain text, HTML gateway pages, empty bodies, and 200 responses that are not what was expected. The raw response (secrets removed) is under "Technical details".
- **Background jobs keep their reason.** If a job fails, the full original error is saved with it, shown in the job panel, in Generation History and in the creation detail, and survives refreshes and restarts. A failed job is never shown as completed.
- **Polling failures are not hidden.** While status checks are failing, the job shows a warning with the actual error and keeps retrying. If it gives up, the message includes the last error received.
- **Download problems** (for example a missing file) are explained too, with the backend's own message.
- **Internal errors** show the exception type and message plus an error id to look up in the backend log. Stack traces are never sent to the browser.
- **Secrets never leak.** API keys, bearer tokens and the endpoint token are removed from messages, details and logs at any log level.

The backend logs one line per failure (status, code, stage, message) to help with debugging.

## Run

Windows PowerShell shortcut (starts both services in their own windows and opens the browser): `.\scripts\start-app.ps1`

Or manually, two terminals.

**Backend** (from `backend/`, virtual environment active):

```bash
python -m app
```

This serves the API on http://127.0.0.1:8000. For auto-reload while developing: `uvicorn app.main:app_factory --factory --reload`.

**Frontend** (from `frontend/`):

```bash
npm run dev
```

Open http://localhost:5173. The dev server proxies `/api` to the backend.

### Single-process mode

```bash
cd frontend && npm run build
cd ../backend
# PowerShell: $env:FRONTEND_DIST="..\frontend\dist"    bash: export FRONTEND_DIST=../frontend/dist
python -m app
```

Then open http://127.0.0.1:8000.

### Docker

```bash
docker compose up --build
```

Open http://127.0.0.1:8000. Data is kept in `./data`.

## Test with the real API

Do this in order. Each step says what a good result looks like.

1. **Connection.** Start the backend and frontend, open **Settings**, press **Test connection**. Expected: "Connected", with both catalogs listing loaded model rows. If it fails, the message says whether the key was rejected or the URL is wrong.
2. **Model catalogs.** In Settings, **Models** should show "Live from Crynux" for image and video. If it shows "Documented fallback", read the note beside it; the studio still works with documented model names, but those may not be loaded on your project.
3. **Image.** Image Studio, keep the default model, write a prompt, press **Generate**. Watch the panel go Queued, Running, Saved. Expected: an image appears, Download works, and it shows in My Creations.
4. **Text to video.** Video Studio, mode **Text to video**, pick a video model, 3 seconds at the 832x480 preset, press **Generate video**. Videos take minutes. Expected: a playable MP4 with a Download button.
5. **Image to video.** Create a valid tiny input with `python scripts/make_tiny_image.py`, then in Video Studio choose mode **Image to video**, upload that file (image inputs must be 1,000 bytes or smaller; generated images are too large to reuse), generate. Expected: Before and After shown together.
6. **Restart check.** Stop and restart the backend. Your creations, prompts and history should still be there.

Or run all of it from the command line while the backend is running:

```bash
python scripts/smoke_test.py
```

Options: `--only image|video|i2v`, `--image-model <id>`, `--video-model <id>`, `--timeout <seconds>`. The image-to-video step uploads a tiny generated PNG (under the 1,000 byte limit). It writes `smoke-test-results/report.md` with the model, Crynux task ID, the submitted payload (media redacted), the last Crynux status response, the full structured error if a step fails, and the saved file path for each step. If anything fails, paste that report back so the failure can be diagnosed from the real responses. The same payload and status data is visible per job in the creation detail view under "Submitted payload" and "Last Crynux status response".

Real generations consume Crynux credits.

## API integration details

Base URL is your project Base URL; auth is `Authorization: Bearer <key>`. The studio uses the Raw Task API for both images and video, so everything shares one asynchronous pipeline.

| Studio action | Crynux call |
|---|---|
| Model discovery | `GET /models/image`, `GET /models/video` |
| Create image task | `POST /inference_tasks` with `task_type: 0` |
| Create video task | `POST /inference_tasks` with `task_type: 3` |
| Poll | `GET /inference_tasks/<id>` |
| Download image | `GET /inference_tasks/<id>/images/<index>` |
| Download video | `GET /inference_tasks/<id>/video` |

`task_args` is sent as a JSON string, as the docs require. Video mode is chosen by which inputs are present, matching the documented priority (animate, video, references, keyframes, last frame, audio with image, image, text).

Studio endpoints: `GET /api/health`, `GET /api/config/status`, `POST /api/config/test`, `GET /api/models`, `POST /api/generations/images`, `/videos`, `/image-to-video`, `GET /api/generations`, `GET /api/generations/{id}`, `GET /api/generations/{id}/media`, `POST /api/generations/{id}/regenerate`, `DELETE /api/generations/{id}`, `GET /api/credits`, plus uploads, prompts, experiments and settings. Interactive docs: http://127.0.0.1:8000/docs.

## Assumptions and known limitations

These are the places where the studio chooses a sensible default because Crynux does not document the answer. Real testing will confirm or correct them.

- **Model capabilities are inferred from model names.** The catalog endpoints list models, not modes. The model picker labels these as "inferred". Use experimental modes to try others.
- **Frame counts round to 4k+1 and sizes snap to multiples of 16**, the layout Wan-family models use. Set an exact frame count under Advanced to bypass the rounding.
- **Quantization and dtype** come from the catalog row for your model. When the catalog lacks them, documented 24 GB defaults are used for known models and `bfloat16` otherwise. The studio always sends a concrete dtype (`float16`, `bfloat16` or `float32`), never `auto`, because Crynux rejects `auto` for a model whose loaded-models row has no dtype. A dtype outside those three fails locally, before submission, with a message naming the model.
- **Image inputs are limited to 1,000 bytes** and are never resized (see above). This makes real photos and generated images unusable as inputs, so "From creations" and "Make video" mostly refuse. Video and audio input size limits are not documented; they are sent as uploaded (50 MB upload limit).
- **No audio generation.** Crynux documents audio only as an input for audio-driven video, so there is no "generate soundtrack" option.
- **No camera controls.** Camera and motion chips add words to your prompt; the API has no camera parameters.
- **Credits are not shown.** Crynux documents no usage API. Settings shows local counters and an estimate of video fee units.
- **No cancel.** Crynux documents no cancel call. Deleting a running job stops tracking it, but the task may still run.
- **Error classification is a best guess.** Crynux's error body formats and rate limits are undocumented, so errors are classified by HTTP status and message text (invalid key, credits, rate limit, unavailable model, and so on). Whatever the shape, Crynux's own message and the raw response are shown, so real-world surprises are visible instead of hidden.
- **Database upgrades are limited to adding columns.** Existing SQLite databases are upgraded automatically (a missing column is added, nothing is dropped). Other schema changes would still need `data/studio.db` moved aside.
- **Social presets** choose native generation sizes. The studio does not crop or resize results afterwards.
- **Screenshots** are not included; run the app and capture your own.

## Try it without a Crynux key (mock mode)

A controlled mock of the Crynux API ships with the project, so you can use every screen, and rehearse failures, without credits. It speaks the same protocol over real HTTP, makes real PNG and MP4 files (needs `ffmpeg` on PATH), and rejects payloads that break the documented rules.

Windows PowerShell (after the install steps):

```powershell
.\scripts\start-mock.ps1
```

Or by hand, in three terminals (backend virtual environment active for the first two):

```powershell
# 1. mock Crynux, from backend\
python -m uvicorn tests.mock_crynux.server:app --port 9100
# 2. studio backend pointed at the mock, from backend\
$env:CRYNUX_API_KEY="mock-key-123"; $env:CRYNUX_BASE_URL="http://127.0.0.1:9100/api/tokmock1234/v1"; $env:DATA_DIR=".\data-mock"; python -m app   # seeds the local dev account; or connect these in the app instead
# 3. frontend, from frontend\
npm run dev
```

Put these tokens in a prompt to trigger behaviour: `[FAIL]` job fails, `[SLOW]` takes about 25 s, `[NOMEDIA]` success but files are gone, `[CORRUPT]` garbage file, `[BADSTATUS]` unreadable status, `[NOID]` no task id. The mock only proves the studio's own behaviour. It does not prove anything about the real Crynux service.

## Tests

Everything below runs without a Crynux key. See `docs/TEST-REPORT.md` for the latest results, the defects found and fixed, and what is still unverified.

| Suite | What it covers | Command |
|---|---|---|
| Backend (171) | payload builders, job lifecycle, retries, restart recovery, error parsing and propagation, the image limit across every workflow, storage, API, plus integration tests over real HTTP against the mock | `cd backend; pytest` |
| Frontend (123) | utilities, API client, self-healing fetch, components, job panel states, Video Studio gating and validation, error boundary | `cd frontend; npm test` |
| Type check and build | strict TypeScript, production bundle | `cd frontend; npm run typecheck; npm run build` |
| Browser end-to-end (123) | real Chromium driving the whole app against the mock: both studios and all video modes, gallery, history, prompts, experiments, settings, secrecy, reliability (slow, flaky, restarts, hard kill, refresh mid-job), error reporting for every failure class, the 1,000 byte image limit in every workflow, desktop and phone layouts | `cd e2e; pytest` |

First-time browser setup: `pip install -r e2e/requirements.txt` then `python -m playwright install chromium`. By default the browser suite starts the Vite dev server; set `E2E_MODE=prod` to test the production build served by the backend instead. If you already have a Chromium, set `E2E_CHROMIUM_PATH`. Screenshots of the main screens are written to `docs/screenshots/`.

PowerShell shortcut for everything except the browser suite: `.\scripts\run-tests.ps1` (add `-E2E` for the browser suite).

The real-API checklist above ("Test with the real API") is still required before you can rely on live generation.

## Project structure

```
crynux-creator-studio/
  .env.example  .gitignore  Dockerfile  docker-compose.yml  README.md
  shared/        limits.json   (the one place the image size limit is defined)
  scripts/       smoke_test.py  make_tiny_image.py  start-app.ps1  start-mock.ps1  run-tests.ps1
  e2e/           Playwright browser tests + harness (conftest.py, test_01 ... test_08)
  docs/          TEST-REPORT.md  screenshots/
  backend/
    requirements.txt  requirements-dev.txt  pytest.ini
    app/
      main.py  config.py  db.py  models.py  schemas.py  seed_prompts.py  limits.py  errors.py
      crynux/     client.py  catalog.py  builders.py
      services/   jobs.py  generations.py  media.py  media_inputs.py  imaging.py  serialize.py
      routers/    system.py  generations.py  uploads.py  prompts.py
    tests/        conftest.py  test_api.py  test_builders.py  test_mock_http.py  test_errors.py  test_job_errors.py  test_upload_limit.py
      mock_crynux/  server.py   (controlled mock of the Crynux API)
  frontend/
    package.json  vite.config.ts  tailwind.config.js  components.json
    src/
      App.tsx  main.tsx  index.css
      lib/        api.ts  hooks.ts  types.ts  presets.ts  utils.ts  limits.ts  sniff.ts
      components/ AppShell  JobPanel  CreationDialog  Dropzone  pickers  common  ErrorBoundary  ErrorNotice
        ui/       index.tsx  toast.tsx
      pages/      CreatePage  ImageStudio  VideoStudio  CreationsPage  HistoryPage  PromptsPage  SettingsPage
```

UI primitives follow the shadcn/ui pattern (class-variance-authority plus a `cn` helper) and `components.json` is included, so `npx shadcn add` works if you want more components.
