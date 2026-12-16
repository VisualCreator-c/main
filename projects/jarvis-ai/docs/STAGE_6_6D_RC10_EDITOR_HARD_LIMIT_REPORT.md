# JarvisAI Stage 6.6D RC10 — Immediate editor quotas

## User-reported regression

The RC9 clipboard handler bypassed live validation and assigned `_last_text` even
when pasting more than the allowed number of commands. A user could therefore
place 1000 commands in the editor, although WorkflowService refused to save them.
The user reasonably expected the editor itself to respect the license quotas.

## Fix

- Clipboard insertions are checked **before** changing the QTextDocument.
- If an insertion increases the count of nonblank commands or per-line nonspace
  character violation, it is **rejected as a whole**, preserving previous text
  and giving an explicit status explaining the relevant limit.
- A script with exactly 20 commands and a trailing clipboard newline remains
  valid for MAX scenarios. Blank lines don't count toward the command quota.
- Selection-based replacement, including Unicode text (UTF-16 cursor offsets),
  is previewed using Qt's selection API to avoid incorrect offsets.
- Existing over-quota workflows loaded after tier downgrade are not erased;
  edits that reduce/equal existing violations are permitted for repair.
- Live typing and saved-workflow validation still enforce the same quotas.
- Tab/Shift+Tab and the existing UI appearance are unchanged.

## Limits (unchanged)

| Tier | Macro commands | Scenario commands | Nonspace characters per command |
|---|---:|---:|---:|
| PRO | 15 | 10 | 35 |
| MAX | 25 | 20 | 60 |

## Validation

- Targeted `python -m unittest` run: 40 tests, 0 errors, 15 skipped for
  PySide6 GUI dependency unavailable in Linux container.
- Source syntax compiled successfully.
- Full test suite was attempted but did not finish within the environment's
  execution budget; its result is **not** claimed as a pass.
- Qt clipboard/key event behavior and UI automation require confirmation on
  a real Windows installation with PySide6.

## Installation

Use the small patch on an existing RC9 project (default C:\JarvisAI).
The PowerShell installer checks SHA-256 of all existing changed files,
backs them up, tests Python syntax and focused tests, and rolls back on failure.
It does not alter model files, subscriptions, user workflows, or dependencies.

## Windows manual smoke test

1. Start JarvisAI from `C:\JarvisAI` using `scripts\run.ps1`.
2. In MAX scenario editor: Ctrl+A, paste 20 commands with final newline.
   Expected: the new content replaces the old one.
3. Select all and paste 21 or 1000 commands. Expected: text **stays unchanged**,
   a red/regular status warning explicitly says insertion was canceled.
4. Use Tab/Shift+Tab on selected lines and Ctrl+Z to verify indentation remains.
5. On PRO scenario, 10 commands permitted / 11 rejected; PRO macro 15/16;
   MAX macro 25/26.
6. Saving / running over-limit data by bypassing GUI is still prohibited.

## Not part of this patch

The screenshot also showed `открой клаудфлэр` failing to launch Cloudflare One Client.
That application discovery issue is separate and is not claimed as resolved.
