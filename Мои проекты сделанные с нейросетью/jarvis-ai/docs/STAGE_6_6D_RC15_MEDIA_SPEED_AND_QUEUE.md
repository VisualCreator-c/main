# Stage 6.6D RC15 — faster verified checks & ordered YouTube results

## User issue and scope

The user's «Геймерский режим» reached the final step, but `workflow.play_first_result` stalled and returned `media_play_unconfirmed`. An unrelated voice command «включи следующее видео» sometimes opened a video the user did not expect. The investigation used the attached screenshot and the RC14 full source archive; a live Windows browser was **not** available in the build environment.

## Implemented

1. **Faster, still verified UIA polling** (`ui_automation/integrations.py`): check immediately, then adaptive delays (0.08 to 0.25 seconds); the maximum wait is not removed for slow pages. The lookup of page Document and address-bar URL now uses **one bounded tree traversal**, rather than two. YouTube search-result readiness stays bounded (10 seconds); player readiness now waits up to 4.5 seconds (was 7); confirming a clicked Play button up to 2.5 seconds (was 4). These are *maximum polling budgets*, not fixed delays or measured Windows performance. No success is invented if playback status is inaccessible.
2. **Result ordering**: the first-result implementation records up to 20 distinct, observed YouTube `/watch?v=` links in their actual UIA order, in the currently selected browser window. Duplicate links are discarded; unrelated domains, unknown video identifiers and other tabs are not used. The queue is stored **in memory only** for the Jarvis instance.
3. **Correct next/previous video**: use the verified current YouTube URL and saved search result order; navigate to the *adjacent result in the existing browser tab*, then verify the URL. If the original queue is unavailable, a `Shift+N/P` action is only permitted when a **real YouTube playlist and index** are confirmed by the address bar, and the destination is checked for the same playlist and adjacent index. Otherwise fail clearly instead of launching an arbitrary recommendation. User can intentionally start a new search to create a new queue.
4. **Read-only active-tab probe** (`WindowsUIAutomation.youtube_active_url`, `scripts/youtube_active_tab_probe.py`): verify the foreground browser window, its process and its visible YouTube address-bar URL. A page title or page content alone cannot establish the current watch URL.
5. **Generic scenario retries**: reduced unnecessary *pause between UNKNOWN re-checks* from 0.8 to 0.35 seconds, preserving three attempts and TRUE/FALSE/UNKNOWN semantics. Other workflow timeouts and intentional user `подожди` commands are unchanged.
6. **Player controls**: accept common accessibility labels `Play video`, `Pause video`, Russian equivalents. The returned result distinguishes *page verified* from *playback verified*; visiting a watch URL is not proof of actual playback.

## Limitations and safety

- The generic fallback cannot prove that video is playing if YouTube/Yandex does not expose a player status via UIA. In this case, `media_play_unconfirmed` is **still correct**, but the wait is shorter. A future optional browser-extension bridge with user consent could verify HTML5 video state more reliably.
- Next/previous commands are intentionally conservative without a trusted queue or playlist. YouTube's unsolicited recommendation is **not** the next search result.
- Browser accessibility and Yandex address-bar naming can change by version; verify on the target Windows machine. There are no injected browser scripts, network calls, screen uploads, or blind coordinates.
- No changes to UI look, licensing, model downloads or macro/scenario limits (PRO: 15/10 & 35 non-whitespace chars; MAX: 25/20 & 60 non-whitespace chars).
- The patch does not change the Tesseract OCR algorithm or aggressively lower OCR confidence; those checks may still take time on complicated windows. A blanket reduction would compromise reliability.

## Testing

Targeted new RC15 tests exercise ordering, wrong tabs, queue end, safe playlist fallback, URL provenance and immediate polling. Existing browser/media, voice context and Happ tests are reused. See installer test output. Tests can be run from the project root with:

```powershell
$env:PYTHONPATH = 'C:\JarvisAI\src'
.\.venv\Scripts\python.exe -m unittest tests.test_stage66d_rc15_youtube_queue_speed tests.test_happ_and_media tests.test_stage66d_generic_browser_media tests.test_stage66d_browser_tab_reuse tests.test_workflows_contextual_media -v
```

Windows-only test steps:

1. Make YouTube search results visible in Yandex Browser, run the user’s scenario through `запусти первое видео`.
2. If it reports playback unconfirmed, do not assume the video did not start; inspect whether the player exposes Play/Pause accessibility labels.
3. Manually ask «следующее видео» after Jarvis opened the first result. It must go to the *second* visible search result in the same tab, not an arbitrary recommendation; repeat for third and previous. If the browser's UIA URL cannot be read, no jump should be made.
4. `cd C:\JarvisAI` and run `.\.venv\Scripts\python.exe scripts\youtube_active_tab_probe.py --delay 5`. Switch to the YouTube tab during the countdown. It prints the verified URL without touching playback.
5. Verify that work with Happ/Cloudflare, saved scenarios, PRO/MAX limits and editor behaviour is unchanged.

Do not replace the user's main project with the full ZIP; prefer the version-checked patch, which makes backups and refuses unknown file changes.
