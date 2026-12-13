# Changelog

## GUI 1.1

- Buzzheavier now puts a Cloudflare "Verify you are human" check in front of file pages, which made downloads fail with "Could not resolve downloadable URL ... Unexpected redirect response". When the GUI hits that check it opens a small verification window (Edge WebView2 via `pywebview`); tick the box once and the download link is fetched from inside the verified window.
- The verification is reused: the window's browser profile is kept in `%LOCALAPPDATA%\BuzzheavierToolGUI\browser-profile`, and its cookies and user agent are passed to the download engine, so later files in a batch (and later runs) only ask again when Cloudflare expires the clearance.
- The CLI now reports the Cloudflare check clearly instead of retrying until it gives up.
- New dependency for the GUI: `pywebview` (installed by `build_gui_exe.ps1`).
- "Verify Now (Human Check)" button opens the check on demand; expired or deleted files are detected and reported instead of leaving the window open.
- Download queue: right-click / Ctrl+C / double-click to copy URLs, filenames, details or whole rows; horizontal scrollbar; Clear Failed and Clear All buttons.
- Right-click Cut / Copy / Paste / Select All in every text box; Copy Log button; Show Log now visible when the window is maximized.
- Window opens sized to its content (fixes hidden action buttons with Windows display scaling); action buttons stay visible when the window is short.
- Pause / Stop now stops a download mid-file and keeps the .part file for resume.
- Fixed lost log and progress output when the size check and a download ran at the same time.
- Mirror latency checks run in parallel, skip a mirror after its first failure, and are cached for 10 minutes.

## 0.2.2

- Fixed uploads stalling and never finishing on slow links or big files: part transfers (multipart `PATCH` and single-part `PUT`) now pass `stream=True`, so `curl_cffi` applies a low-speed watchdog instead of a fixed 20-second total request timeout (parts taking longer than 20 s were aborted with `curl: (28)` and retried from scratch forever).
- Fixed `HTTP 413` on large files: auto-selected part size is capped at 100 MiB (the server rejects oversized parts, observed with 2 GiB).

## 0.2.1

- Fixed uploads broken by the `curl_cffi` switch: file-like upload bodies (multipart part reader and single-part reader) are now streamed via `content=`, because `curl_cffi` rejects them in `data=` with `TypeError: data must be dict/list/tuple, str, BytesIO or bytes`.
- App icon switched to the first variant (hex-arrow).

## 0.2.0

- Switched HTTP transfers to `curl_cffi` with Chrome impersonation to pass Cloudflare checks, keeping `requests` as a fallback.
- Fixed downloads looping in the resolve step: the standard redirect is tried first, and redirects that point to a page instead of a file are skipped.
- Metadata checks reject HTML responses, so a page is never saved as a file.
- Download token is refreshed between resolve retries.

## 0.1.0

- Initial source import.
- Added standalone Windows EXE build configuration.
- Added documentation for interactive, download, upload, and EXE build flows.
- Accepted quoted Windows drag-and-drop paths.
- Added mirror latency checks for automatic host selection.
- Added direct-download URL handling.
- Added interactive 50 MiB, 100 MiB, auto, and custom upload part-size choices.
