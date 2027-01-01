# Test report: Crynux Creator Studio

Scope: the application's own behaviour, tested against a controlled **mock** of the Crynux API.
**Real image and video generation has not been verified.** No real API key or credits were used, and nothing here proves how the live Crynux service responds.

## What was run

| Suite | Tests | Result |
|---|---|---|
| Backend unit and integration (`backend/`, includes tests over real HTTP against the mock server) | 171 | 171 passed, 0 failed |
| Frontend unit and component (`frontend/`, Vitest + Testing Library) | 123 | 123 passed, 0 failed |
| TypeScript strict check | n/a | clean |
| Production build (`npm run build`) | n/a | succeeds (about 299 kB JS, 91 kB gzipped) |
| Browser end-to-end, Vite dev server (`e2e/`, real Chromium via Playwright) | 123 | 123 passed, 0 failed |
| Browser end-to-end, production build served by the backend | 123 | 123 passed, 0 failed |
| **Total executed** | **540** | **540 passed in the final runs** |

Every browser test also fails if the page logs a console error or makes an unexpected failing `/api/` request.

Browser: Chromium 158 on Linux, desktop 1440x900 and 1920x1080, phone 390x844 with touch. Firefox and Safari were not tested.

## Coverage by area

- **Startup:** mock server, backend and Vite dev server boot; page loads; every route reachable; console and backend log clean.
- **Image Studio:** prompt, negative prompt, model and GPU tier choice, presets and custom sizes, 1 to 4 images, seed, steps, guidance; progress; result display; both downloads (real PNG); saved prompts; reference upload including a multi-megabyte file that must be shrunk to fit Crynux's 1 MB limit; wrong file type; empty prompt; oversized width; failed job; insufficient credits; regenerate; custom model rejected by the service.
- **Video Studio:** text to video (playback verified: the video element decodes and plays), image to video from an upload and from an earlier creation with before/after, first and last frame, keyframes, references, video edit with mask, character animation and replacement, audio driven, automatic model switching, dimming and warnings for modes a model does not list, experimental mode (the studio lets you try and shows Crynux's rejection verbatim), parameter validation, failed jobs, regenerate without duplicates, MP4 download.
- **Gallery and history:** metadata, filters, search, detail view, download, delete (record and file), experiments, persistence after refresh and after backend restart, failed jobs never shown as successful, no duplicates, live status in the history table without refreshing.
- **Settings and configuration:** connection test, live model catalog, saved defaults applied to the studios, missing configuration, wrong API key, unreachable host, malformed base URL, empty and unusable catalogs with fallback, and a sweep showing the API key and unmasked endpoint token never appear in any response body, page, browser storage, backend log or database.
- **Reliability:** slow responses, long-running jobs, navigating away mid-job, dropped connections, 503 and 429 responses, connection drop while creating a task, tasks with no id, corrupt result files, results that vanish, garbled status payloads, non-JSON gateway errors, missing media files, missing reference files, backend restart mid-job, hard kill (SIGKILL) with SQLite integrity check, refresh mid-generation, double click, repeated request ids, 8 concurrent jobs, backend down and recovery.
- **Responsive:** no horizontal page overflow on any page at phone size, navigation drawer, two-column gallery, dialogs fit the phone viewport, video mode bar scrolls inside itself, history table scrolls inside its container, touch target sizes.

## Defects found and fixed

Each was reproduced first (by a failing browser or unit test, or by inspecting a screenshot), then fixed, then verified by the same test and a full regression run.

| # | Defect | Root cause | Fix |
|---|---|---|---|
| 1 | A status response without a usable status made a job poll until the 4 hour deadline | An empty status was treated as "still running" | After 5 unusable responses the job fails with a clear message and the raw payload is kept for diagnosis (`backend/app/services/jobs.py`) |
| 2 | A creation whose file was missing showed a broken-image icon with no explanation | No error handling on media elements | "File missing" placeholder in cards and result panels, with a way forward (`common.tsx`, `JobPanel.tsx`) |
| 3 | Refreshing the browser mid-generation lost the running job and the form | Job id lived only in component state | Job id kept in the URL (`?job=`); form settings restored from the job (`hooks.ts`, both studios) |
| 4 | With the backend down, pages looked empty ("No creations match") and nothing said why | Fetch errors were ignored; empty state shown when no data | Global "Cannot reach the studio backend" banner, spinners instead of false empty states, fetches that retry and heal on their own, sidebar says "Backend offline" |
| 5 | A job started elsewhere took up to 15 s to appear in History and never appeared in My Creations without a reload | Idle polling too slow or absent | History refreshes every 5 s, My Creations every 10 s when idle, faster while jobs run |
| 6 | Generate could be clicked before models loaded, giving "Choose a model first" | Button not gated on the catalog | Button disabled and picker says "Loading models..." |
| 7 | One bad data payload during rendering would blank the entire app | No error boundary | `ErrorBoundary` per screen with Try again and Go home (found by a unit test crashing) |
| 8 | Status badges unreadable over bright thumbnails | Translucent badge on arbitrary image | Solid backdrop behind badges |
| 9 | In the gallery, a card stretched to match a taller neighbour showed its image floating below an empty band | Buttons vertically centre their content | `flex-col justify-start`; regression assertion added and shown to fail without the fix |
| 10 | Phone: the result panel landed low on screen after Generate | Panel was too short to scroll into place | Minimum height on small screens |
| 11 | Details showed "Model" twice; image jobs said "Video can take several minutes"; the Queued step repeated "queued"; failed cards said "Failed" twice | Copy and duplication | Cleaned up |

Test infrastructure issues also fixed (not application defects): the mock clamped both image dimensions instead of scaling proportionally; test locators that matched two elements; tests that kept data between runs; and a harness trap where leftover processes from an aborted run could be silently reused (the harness now refuses to start if its ports are occupied).

## Remaining limitations

- **Nothing has been verified against the real Crynux service.** Response shapes the studio had to guess may differ: the model catalog payload, status fields, error bodies, rate limits, credits. The mock was written from the public docs, so it shares any misreading of them.
- **Model capabilities are inferred from model names.** Real models may support more or fewer modes. The studio labels these as inferred and the experimental switch exists for this reason.
- **A crash in the instant between Crynux accepting a task and the studio saving its id** leaves a task the studio cannot find. After restart that job is marked failed ("interrupted") instead of being resubmitted, to avoid paying twice. The window is tiny but real.
- **No cancel.** Crynux documents no cancel call; deleting a running job only stops tracking it.
- **Windows:** the PowerShell scripts and the Windows branches of the test harness were written but not executed here (no Windows or PowerShell available). The browser suite ran on Linux.
- **Browsers:** Chromium only. No Firefox or Safari testing, and no screen-reader or full keyboard audit beyond semantic roles and labels.
- **Load:** the heaviest tested scenario was 8 concurrent jobs.
- **Visual review** was done by eye on the main screens (listed below), not pixel-diffed.
- Video decoding was verified with H.264 files made by ffmpeg; Crynux's actual codec is unverified.

## Screenshots

In `docs/screenshots/`, produced by the browser tests:

| File | Screen |
|---|---|
| `01-create-home.png` | Create home |
| `02-image-generating.png`, `03-image-result.png` | Image Studio generating and finished |
| `04-invalid-upload-toast.png`, `05-image-failed.png` | Invalid upload message, failed job |
| `06-video-generating.png`, `07-video-result.png` | Video Studio generating and finished |
| `08-image-to-video-before-after.png` | Image to video with before/after |
| `09-keyframes-inputs.png` | Keyframes inputs |
| `10-unsupported-mode-warning.png`, `11-experimental-mode-rejected.png` | Honest status for unsupported and experimental modes |
| `12-gallery.png`, `13-creation-detail.png`, `14-experiment-notes.png` | Gallery, detail, experiment notes |
| `15-history.png`, `16-prompt-library.png` | History, prompt library |
| `17-settings.png`, `18-not-configured.png`, `19-invalid-key.png` | Settings, missing configuration, invalid key |
| `20-missing-file-card.png`, `21-backend-down.png` | Missing file, backend unreachable |
| `22` to `31` | Phone layouts: menu, home, gallery, dialog, image studio and result, video studio, history, prompts, settings |
| `32`, `33` | Wide desktop layouts |

## Readiness for real Crynux integration

The application is ready for **real API testing**, not yet proven for real generation. It handles slow, failing, malformed and interrupted responses without crashing or losing saved data, never exposes the key, and keeps the raw payloads and Crynux responses of every job so real-API differences can be diagnosed quickly. The next step is the "Test with the real API" checklist in the README (or `python scripts/smoke_test.py`), then fixing whatever the real responses reveal.


---

# Update: real error messages and the 1,000 byte image limit

Scope: (1) every failure must show what failed and why, in the service's own words, and keep that reason in job history; (2) an image larger than 1,000 bytes must never reach Crynux. Verified against the mock only. Nothing here was tested against the live Crynux service.

## Results

| Check | Result |
|---|---|
| Backend tests (new: `test_errors.py`, `test_job_errors.py`, `test_upload_limit.py`, extended `test_mock_http.py`) | 171 passed (was 45) |
| Frontend tests (new: limits, content sniffing, error notice, upload component, both studios, picker, dialog, API client) | 123 passed (was 40) |
| TypeScript strict check | clean |
| Production build | succeeds |
| Browser end-to-end, dev server (new `test_08_errors_and_limits.py`: 43 tests) | 123 passed |
| Browser end-to-end, production build | 123 passed |

## How the two promises were verified

**An oversized image never reaches Crynux.** For each of the 8 image-accepting workflows (Image Studio reference/edit, image to video, first frame, last frame, keyframe, image reference, character image, audio-driven image) the browser tests check, with a real file of exactly 1,001 bytes: the message beside the upload, Generate disabled, **no request to `/api/uploads`**, **no generation request**, and the mock's own counters (`create_attempts` unchanged, `oversize_rejected` zero). The same eight workflows then confirm an image of exactly 1,000 bytes is accepted and completes. Backend tests repeat this for uploads and for earlier-creation sources, across 12 request shapes, plus boundary tests at 999, 1,000, 1,001, 1,024 and 250,880 bytes for PNG and JPEG, content-versus-name checks, a configurability test, regeneration re-checks, and a test that the job layer refuses an oversized file even if the earlier checks are bypassed. The images are sent byte for byte (verified against the mock).

**When something fails, the reason is on screen.** Browser tests drive each failure class and assert the exact text, the HTTP status, the stage and the instruction: a Crynux validation error (`task_config.height (464) must be divisible by 32.`, verbatim, for both video and image), authentication failure, server error (500), five unexpected response formats (HTML page, plain text, FastAPI-style list, empty body, success without a task id), network failure, a real timeout (with proof the request was not retried), polling failing after a successful submission, failing status checks while a job is still retrying (then recovering), a task failing on Crynux, a download failure, a rejected submission, and a model-catalog problem. Failed jobs are then opened from Generation History, after a page refresh and after a backend restart, and the original error is unchanged. Backend tests cover every error shape the parser accepts and that API keys and the endpoint token never appear in messages, details or logs.

## Defects found and fixed during this work

| # | Defect | Fix |
|---|---|---|
| 1 | httpx's own request log line contained the endpoint token (found by the secrecy test; production hid it only by silencing the logger) | Redaction filter on the logger itself, effective at any log level |
| 2 | A width of 5000 produced the error "got 5008": the studio silently rounded the size before sending, so the message cited a number the user never typed | Sizes are validated locally against the allowed range using the user's own number, and nothing is sent |
| 3 | Reference images were silently shrunk to fit a size limit, the opposite of what is required | All resizing and recompression removed; images are sent untouched or rejected |
| 4 | Polling failures ended as "Lost contact with Crynux" with the underlying error discarded | The last real error (status and message) is kept and shown; failing checks are visible while the job still retries |
| 5 | A rejected file crashed the preview where the browser cannot make an object URL | Preview creation is resilient; the file is shown without a preview instead |

Test-side issues also fixed: many locators matched both the error message and its metadata line (both correct on screen), and the sandbox was paused and restored between calls, which killed long background test runs, so the suites are now run in per-file chunks that finish within a single call.

## Remaining limitations

- **How Crynux counts the limit is unverified.** The studio measures the raw file bytes of each image, as specified. If Crynux actually measures the base64 data URL, the effective limit would be about 750 raw bytes, and the limit in `shared/limits.json` should be lowered.
- **Crynux's real error formats are unknown.** The parser handles every common shape and falls back to showing the raw response, but categories and hints are heuristics from status codes and message text.
- **The limit makes most useful inputs impossible.** Real photos and generated images are far larger than 1,000 bytes, so "From creations" and "Make video" mostly refuse. That is what was asked, but it is a real usability cost.
- Local size validation covers width and height only; other numeric fields rely on the backend's validation message (still shown in full).
- Unchanged from before: Windows PowerShell scripts and harness branches not executed, Chromium only, no real-service verification.

## New screenshots (in `docs/screenshots/`)

| File | Screen |
|---|---|
| `34-upload-rejected.png` | An oversized image rejected beside the upload, with removal |
| `35-picker-limit.png` | Previously generated images dimmed because they exceed the limit |
| `36-validation-error.png` | A Crynux validation error shown verbatim with the status, instruction and raw response |
| `37-auth-error.png` | Authentication failure with Crynux's own message |
| `38-status-check-warning.png` | Failing status checks shown while the job keeps retrying |
