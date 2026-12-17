---
name: kdev-patch-series
description: >-
  Prepare, verify, stage, and iterate Linux kernel patch series (PATCH or RFC
  PATCH, v1 -> v2 -> vN) from linux/ into UndineD Maildir Drafts via UndineD
  MCP (stage_patch_series) without ever sending email over SMTP. Handles
  worktree/StGit hygiene, pre-submission quality gates (local Sashiko review,
  non-ASCII diff scanning, checkpatch.pl, out-of-tree build & QEMU tests),
  fetching upstream Sashiko or LKML review feedback, atomic commit-stack
  updates, and injecting per-patch 'Changes in vN:' notes after '---'. Use when
  asked to post or draft a patch series, prepare an RFC series, address
  sashiko.dev or LKML review comments, or update a series to v2/vN.
---

# Linux Kernel Patch Series Submission & Iteration (`kdev-patch-series`)

## Overview

This skill standardizes the end-to-end lifecycle of submitting a Linux kernel patch series from the `kdevkit` Parent Workspace (`linux/`) and iterating across versions (`v1` -> `v2` -> `vN`) in response to review feedback (from `sashiko.dev` or LKML reviewers).

### Core Safety Invariants

1. **Zero SMTP Transmission**: Never run `git send-email` or send email directly. Always stage drafts into UndineD Maildir `Drafts` via `stage_patch_series` so the human developer reviews and sends manually in the UndineD Web UI.
2. **Zero `linux/` Tree Pollution**: Keep all cover letters, `format-patch` files, notes JSONs, and review reports outside `linux/` under `.kdev/series/<slug>/` or `/tmp/`.
3. **Zero Stray Non-ASCII Characters**: Never stage patches or cover letters containing stray typographic Unicode (such as `U+2014` em-dash, `U+2013` en-dash, smart quotes, or `U+00A0` NBSP), which violates ASCII-only kernel style and disables SideDiff in UndineD.
4. **Fix Valid Local Sashiko Findings Before LKML Posting**: Public `sashiko.dev` automatically reviews LKML submissions. Always run local `linux-sashiko-review` before staging and fix every verified defect so upstream Sashiko stays clean (except intentional tracing per-feature splits prioritizing readability over bisectability; see Phase 2 and the Stable Tagging rules below).
5. **DCO & AI Coding Assistant Rules (`linux/Documentation/process/coding-assistants.rst`)**: Never add AI `Signed-off-by:` or `Assisted-by:` trailers, and never add a human's `Signed-off-by:` on commits authored or modified (code or commit message) by AI. When bumping a series version (`vN` -> `vN+1`), **preserve existing human `Signed-off-by:` trailers intact on any patch that is unchanged between versions**; for any AI-created or AI-edited commits, leave `Signed-off-by:` absent and remind the human developer to review and sign off those commits before sending in UndineD.

---

## Dependencies

This skill orchestrates the following workspace/installed skills rather than reimplementing them:

- **`linux-sashiko-review`**: Local pre-submission and post-revision Sashiko patch review (Mode B subagent default or Mode A CLI).
- **`kdev-build-and-boot`**: Out-of-tree kernel compilation (`build/current/`) and QEMU verification.
- **`undine-mcp-review`**: UndineD MCP API reference (`stage_patch_series`, `get_email`, `search_emails`, `get_thread_context`, `list_recent_emails`).

---

## Quick Start

```bash
HELPER=".agents/skills/kdev-patch-series/scripts/series_helper.py"

# 1. Scan commits and cover letter for stray non-ASCII characters
"$HELPER" check-ascii --repo linux --range BASE..HEAD --cover .kdev/series/<slug>/cover.md

# 2. Fetch upstream sashiko.dev findings for a posted series
"$HELPER" fetch-sashiko "https://sashiko.dev/#/patchset/<msg-id>" \
  --output .kdev/series/<slug>/sashiko-v1.json

# 3. Stage v2 RFC series with cover letter and per-patch 'Changes in v2:' into UndineD Drafts
"$HELPER" stage \
  --repo linux --base BASE --head HEAD \
  --version 2 --subject-prefix "RFC PATCH" \
  --cover .kdev/series/<slug>/cover-v2.md \
  --notes-json .kdev/series/<slug>/v2-notes.json \
  --to "Reviewer <reviewer@example.com>" \
  --to "linux-trace-kernel@vger.kernel.org" \
  --cc "linux-kernel@vger.kernel.org" \
  --staging-dir .kdev/series/<slug>/staged-v2 \
  --output .kdev/series/<slug>/stage-v2-result.json \
  --replace-existing
```

---

## Utility Script (`scripts/series_helper.py`)

All programmatic, byte-sensitive work is handled by [`scripts/series_helper.py`](./scripts/series_helper.py) (pure Python 3 stdlib, zero external dependencies, file-based output):

| Subcommand | Purpose | Key Options |
| :--- | :--- | :--- |
| `check-ascii` | Scans `git log -p` and optional cover file for non-ASCII characters (exempting author/trailer headers and `Documentation/translations/` unless `--strict`). Exits `1` if hits found. | `--repo`, `--range`, `--cover`, `--strict`, `--output` |
| `fetch-sashiko` | Fetches public review results from `https://sashiko.dev/api/patch?id=<msg-id>` with cross-process file-lock rate limiting (1 req/s) and exponential backoff on 429/5xx. | `<url-or-msgid>`, `--output` |
| `stage` | Runs `git format-patch --base=...`, merges `--cover`, injects per-patch `Changes in vN:` right after `---`, enforces non-ASCII hygiene, and calls `undined --mcp-stdio` `stage_patch_series` byte-for-byte (preserving raw `\t` tabs). | `--base`, `--version`, `--subject-prefix`, `--cover`, `--notes-json`, `--to`, `--cc`, `--staging-dir`, `--output`, `--replace-existing`, `--dry-run` |

---

## 4-Phase Workflow

### Phase 1: Pre-Flight — Branch, Worktree & StGit Hygiene

Before modifying commits or generating patches, verify the Git state in `linux/`:

```bash
git -C linux worktree list
git -C linux status -sb
git -C linux log --reverse --oneline "${BASE}..HEAD"
```

1. **Detect shared-worktree index drift**:
   - If the same branch is checked out in both `/home/mhiramat/ksrc/linux` and `kdevkit/linux`, moving the branch in one worktree leaves the other with a stale index (appearing as thousands of staged changes).
   - **Never run `git reset --hard` blindly.** First verify `git -C linux diff --stat` is empty AND `git -C linux diff --cached --stat <reflog-old-sha>` is empty to confirm zero local edits would be lost.
2. **Recovering from broken StGit metadata** (when a branch originally created with StGit 0.19 was modified with pure Git):
   - Preserve the verified tip via `git -C linux checkout --detach <TIP>`.
   - Delete the old branch (`git -C linux branch -D <branch>`) and purge ALL stale StGit locations:
     - Refs: `refs/heads/<branch>.stgit`, `refs/patches/<branch>/*`, `refs/stacks/<branch>`
     - Config: `git -C linux config --remove-section "branch.<branch>.stgit"`
     - Metadata directories in **both** `$(git -C linux rev-parse --git-common-dir)/patches/<branch>` **and** `$(git -C linux rev-parse --git-dir)/patches/<branch>`
   - Recreate a clean pure-Git branch: `git -C linux checkout -b <branch> <TIP>`.
   - Verify `cd linux && stg branch -l | grep <branch>` exits cleanly without exceptions.

---

### Phase 2: Pre-Submission Quality Gates

Run **all** gates before staging `v1` and again before staging every `v2..vN`:

1. **Local Sashiko Review (`linux-sashiko-review`)**:
   - Invoke the `linux-sashiko-review` skill on `${BASE}..HEAD`.
   - Cross-verify every finding against `linux/` source code.
   - **Fix every verified valid finding** (even `Low` findings such as missing `SKIP:` reasons in kselftests, `kernel-parameters.txt` patch-split policy, or stale docs) before posting to LKML so upstream `sashiko.dev` reports clean.
   - **Tracing Readability-Split Exception**: For `tracing` fix series intentionally split per affected feature/file to prioritize readability over bisectability, do **not** squash or alter the split when local Sashiko flags only the intermediate bisect window; instead verify the series is defect-free at `HEAD`, document the coupling concisely, and verify stable-branch `Fixes:` alignment (see below).
2. **Non-ASCII Character Scan**:
   ```bash
   .agents/skills/kdev-patch-series/scripts/series_helper.py check-ascii \
     --repo linux --range "${BASE}..HEAD" --cover "${COVER_FILE}" \
     --output ".kdev/series/${SLUG}/ascii-check.json"
   ```
   - Fix any stray `U+2014` (`—`), `U+2013` (`–`), smart quotes, or `U+00A0` NBSP immediately.
3. **Style Check (`checkpatch.pl`)**:
   ```bash
   (cd linux && ./scripts/checkpatch.pl --git "${BASE}..HEAD")
   ```
   - Resolve all errors and style/line-length warnings (100-column limit, indentation, missing `Signed-off-by`).
4. **Out-of-Tree Build & Tests (`kdev-build-and-boot`)**:
   - For userspace tools (e.g., `tools/bootconfig`), build and test out-of-tree (`OUTPUT=/tmp/tool-test/`) so `linux/` stays clean, then remove `/tmp/tool-test/`.
   - Build the kernel out-of-tree (`make -C linux O="${PWD}/build/current" -j"$(nproc)" bzImage`) and run relevant QEMU selftests.
   - For tracing/kernel bug-fix patches with a reproducer, verify the reproducer in QEMU on **both** the unpatched base commit (confirming it fails as described in `Before:`) and the patched branch (confirming it succeeds as described in `Expected:` with clean `dmesg`).
   - Confirm `git -C linux status --porcelain` is empty.

---

### Phase 3: Cover Letter, Recipients & UndineD MCP Staging (`v1` / `RFC`)

1. **Discover Recipients (`get_maintainer.pl`)**:
   Use `--nogit --nogit-fallback` for fast, deterministic MAINTAINERS lookup (avoiding slow git-history scans across dozens of files):
   ```bash
   (cd linux && git format-patch --stdout "${BASE}..HEAD" | \
     ./scripts/get_maintainer.pl --nogit --nogit-fallback)
   ```
   - **`To:`**: Primary subsystem maintainer(s), primary subsystem list (e.g., `linux-trace-kernel@vger.kernel.org`), and any key discussion partner addressed directly by an RFC cover letter (e.g., an LPC collaborator).
   - **`Cc:`**: Secondary subsystem maintainers/reviewers (x86, docs, lib, selftests) and relevant open lists (`linux-kernel@vger.kernel.org`, `linux-doc@vger.kernel.org`, `linux-kselftest@vger.kernel.org`). Exclude the patch author.
   - **Per-Patch `extra_cc` for Treewide/Arch-Specific Patches**: When only specific patches touch multiple architectures (e.g., an `arch/*/` cleanup patch), avoid spamming unrelated arch lists on the entire series; attach `linux-arch@vger.kernel.org` and relevant arch lists via `extra_cc` only on the cover letter (`0/N`) and the specific patch(es).
   - **Verify Active Addresses**: Do not blindly copy old corporate addresses from historical `Fixes:` commits; check recent git history, `.mailmap`, or UndineD inbox for current addresses (e.g., never use obsolete `tom.zanussi@linux.intel.com` — use `Tom Zanussi <zanussi@kernel.org>`).
2. **Draft Cover Letter (`.kdev/series/<slug>/cover.md`)**:
   - Line 1: Full cover subject (`[PATCH 0/N] ...` or `[RFC PATCH 0/N] ...`), followed by a blank line, then hard-wrapped (<= 72 chars) ASCII prose:
     - **v1 / RFC**: It is fine to be thorough (even somewhat verbose) with motivation, background context, design overview, and per-patch summaries (for RFCs: explicitly state it is an RFC, cite relevant discussions such as LPC, and list concrete specification points seeking feedback).
     - **v2+**: Always include a link to the previous version (`Here is the previous version:\n https://lore.kernel.org/all/<prev-cover-msgid>/`, resolved from `stage-v<N-1>-result.json` or UndineD `Sent`), followed by a `Changes in v<N>:` summary covering **only the delta from `v<N-1>`** (omit older `Changes in v<N-1>:` blocks once the link is present). Because reviewers can follow the archive link for full background, `v2+` cover letters should stay concise and focus on the delta rather than repeating detailed patch-by-patch explanations. Keep each bullet concise (**at most 3 lines**, <= 72 chars/line), stating *what changed*; place detailed rationales in reply drafts to the previous review emails.
3. **Stage via `scripts/series_helper.py stage`**:
   - Pass `--subject-prefix "RFC PATCH"` for RFCs or `"PATCH"` for regular series.
   - Always pass `--replace-existing` when updating an unsent draft queue for the same `series_key` so stale duplicate drafts are cleanly replaced. Before replacing an existing draft queue, check `get_email` on the saved cover draft in UndineD so any manual edits made by the user are preserved.
   - Never hand-transcribe large patch diffs into LLM JSON arguments; `series_helper.py stage` reads the `git format-patch` files directly from disk and calls `undined --mcp-stdio` byte-for-byte.
4. **Verify Staged Drafts via UndineD MCP**:
   - Call `undine` MCP `get_email` on the staged cover letter and at least one updated patch to confirm `to_addr`, `cc_addr`, `subject`, `in_reply_to`, raw `\t` indentation, and `Changes in vN:` placement.
   - Report the `series_id`, `draft_id` table, and `http://127.0.0.1:8080/#series/<series_id>` URL so the user can review and send manually in the UndineD Web UI.

### Kernel Patch Commit Message & Standalone Fix Rules

1. **Commit Message Structure (Why Clear, How Concise — Let the Code Speak)**:
   - Explain *what problem occurs*, *why it happens* (root cause / failure path), and the *intent of the fix* clearly.
   - Keep *how the fix is implemented* concise (**2-3 lines**): the diff itself already explains the implementation, so avoid pasting code snippets from the patch or writing nested bullet lists that narrate every branch of the code change.
2. **Stable Tagging & Patch Ordering (`Fixes:` / `Cc: stable@vger.kernel.org`)**:
   - For bug fixes affecting earlier kernel releases, include `Fixes:` and `Cc: stable@vger.kernel.org` in the commit message trailer area only (never add `stable@vger.kernel.org` to the SMTP `Cc:` header).
   - When review or verification uncovers an unrelated pre-existing upstream bug fix targeting a `*-fixes` branch (such as `linux-trace/trace/fixes`), split it onto its own standalone fix branch rather than bundling it into a feature series, since fixes and features follow different merge timelines.
   - When a bug-fix series also includes follow-up cleanups or optimizations, always order **bug-fix patches first (`1..K`)** (with `Fixes:` and `Cc: stable@vger.kernel.org`) and **follow-up cleanups/optimizations last (`K+1..N`)** so stable backports do not depend on non-fix patches, and state this split clearly in the cover letter.
   - **Tracing Readability-First Splitting**: For `tracing` bug fixes, it is acceptable to prioritize **readability over bisectability** by splitting coupled fixes per affected feature/file (e.g., `trace_events.c`, `trace_events_trigger.c`, `trace_events_hist.c`, `trace_eprobe.c`). Do not re-merge the split if local Sashiko flags the intermediate bisect window.
   - **Cross-Branch Stable `Fixes:` Alignment Check**: Whenever multiple related `Cc: stable@vger.kernel.org` patches cite **different** `Fixes:` commits, check which mainline `vX.Y` release introduced each commit AND trace every active `stable/linux-*.*.y` branch log using **both** `git merge-base --is-ancestor <sha> <branch>` and `git log --grep=<sha> <branch>` (because backported commits have different SHAs and reference the upstream SHA in their commit message, e.g., `[ Upstream commit <sha> ]`). Confirm that all coupled patches are selected onto the same target stable branches — and for any older stable branch lacking one of the `Fixes:` commits, inspect the actual code on that branch to verify the remaining patches do not introduce a regression there.
3. **Standalone Patch Staging (`--no-cover`)**:
   - When staging a single patch without a cover letter (`--no-cover`), `series_helper.py stage` automatically moves `base-commit:` (and any `prerequisite-patch-id:` lines) inside the `-- ` signature block (e.g., `-- \nAuthor <email>\nbase-commit: <sha>`).
4. **Tracing Bug-Fix Reproducers (tracefs + Deterministic Method + QEMU Verification)**:
   - Whenever a tracer/ftrace/tracefs bug fix can be reproduced via `/sys/kernel/tracing`, include a `Reproducer:` block (explicitly listing any required Kconfig options), a `Before:` block showing the observed failure, and an `Expected:` block showing the fixed output in the commit description so maintainers can verify the fix directly (wrap lines <= 75 chars for `checkpatch.pl`).
   - Always choose the most deterministic, targeted reproduction method:
     - Prefer pure `tracefs` commands (no fault injection) whenever the error path can be triggered directly (e.g., invalid/unregistered target, instance teardown, conflicting event setup).
     - When `failslab` fault injection is required, use `CONFIG_FAULT_INJECTION_STACKTRACE_FILTER=y` with `/sys/kernel/debug/failslab/require-start` and `require-end` (derived from sorted `/proc/kallsyms` text symbols around the target function), `ignore-gfp-wait=N`, and `echo 1 > /proc/self/fail-nth` to fault the exact call site in a single shot — avoid brute-force `for n in $(seq 1 N)` `fail-nth` loops that depend on fragile allocation counts.
   - Never write untested reproducers or guessed outputs into commit messages: run the exact reproducer in QEMU (`kdev-build-and-boot`) on **both** the unpatched base kernel and the patched kernel to verify `Before:` and `Expected:` before staging.

---

### Phase 4: Review Feedback Triage & Version Iteration (`v2..vN`)

1. **Fetch Feedback**:
   - From `sashiko.dev`: run `series_helper.py fetch-sashiko "<url-or-msgid>" --output .kdev/series/<slug>/sashiko-v<N-1>.json` and read the saved JSON.
   - From LKML replies in UndineD: use `undine` MCP `search_emails` and `get_thread_context` (passing `"hydrate": true`, or targeted `get_email(..., hydrate=true, include_diff=false)` on large threads, when replies have `body_hydrated: false`).
2. **Verify Every Finding Against `linux/`**:
   - Read the exact functions, callers, and Kconfig guards in `linux/`.
   - Separate genuine defects from architectural constraints (e.g., early `setup_arch()` paths running before initrd unpacking) or false positives, and explain clearly what needs a code fix vs. a clarifying code comment vs. a reply.
3. **Rebuild the Patch Stack Atomically (Detached HEAD)**:
   - Checkout detached at the earliest commit requiring edits (`git -C linux checkout --detach <sha>`).
   - Apply targeted fixes directly to the responsible patch and amend, preserving the original author/date. For any commit whose code or commit message was modified by AI (or any newly inserted commit, using `--author` matching the human submitter), do **not** add or keep a human `Signed-off-by:` trailer — leave it for the human to review and sign off before sending.
   - Replay subsequent commits in order via `git -C linux cherry-pick <sha>`, applying fixes only to affected patches. For **untouched** patches that have no code or commit-message changes between versions (`vN` -> `vN+1`), **preserve their existing human `Signed-off-by:` trailers intact**.
   - Add regression tests when appropriate (e.g., `tools/bootconfig/test-bootconfig.sh` or kselftests).
   - Update the branch only after rebuilding cleanly: `git -C linux checkout -B <branch>`.
4. **Re-Run All Phase 2 Gates**:
   - Re-run `check-ascii`, `checkpatch.pl`, build/unit/QEMU tests, AND **re-run `linux-sashiko-review`** on the updated series. Fix any newly surfaced valid findings before staging!
5. **Prepare Per-Patch `Changes in v<N>:` Notes (`.kdev/series/<slug>/v<N>-notes.json`)**:
   - **Preserve Cumulative Per-Patch History**: Unlike the cover letter (which only needs the latest `Changes in v<N>:` delta plus the lore link to `v<N-1>`), **per-patch changelogs after `---` MUST preserve prior versions' `Changes in v<k>:` history** (newest first: `Changes in v<N>:` -> `Changes in v<N-1>:` -> ... -> `Changes in v2:`) unless the user explicitly asks to trim them. Even if a patch is untouched in `v<N>`, carry forward its existing `Changes in v<k>:` blocks from `v<N-1>` so reviewers inspecting an individual patch do not miss earlier changes.
   - **What to Record vs. Omit**:
     - **Record**: code changes, code-comment updates, and **commit message rewrites/tightening** (e.g., `Tighten the commit description.`).
     - **Omit**: trailer-only metadata additions such as adding `Cc: stable@vger.kernel.org`, `Fixes:`, or review tags.
   - **Brevity Rule (`<= 3 lines per bullet`)**: Every `Changes in v<N>:` bullet (in both per-patch notes and the cover letter) MUST be **at most 3 lines** (<= 72 chars/line) and state concisely *what changed*. Do **not** embed long root-cause analyses or design rationales inside `Changes in v<N>:` — put those explanations in reply drafts to the previous Sashiko/LKML review emails (Step 7).
   - For fresh series, keep Git commit messages clean (do **not** embed `---\nChanges in vN:` inside Git commit messages) and create a JSON map keyed by 1-based patch index containing the full cumulative changelog block (newest version first) for every patch that has any `v2..v<N>` history:
     ```json
     {
       "1": "Changes in v3:\n - Tighten the commit description.\n\nChanges in v2:\n - Track each open brace's source position in open_brace_pos[]...",
       "2": "Changes in v2:\n - Fall back to index 0 in setup_boot_config() under CONFIG_BOOT_CONFIG_FORCE=y..."
     }
     ```
     `series_helper.py stage --version <N> --notes-json ...` automatically preserves blocks starting with `Changes in v<k>:` (or wraps bare bullets with `Changes in v<N>:`) and injects them right after `---` (between trailers and the diffstat), so `git am` strips them cleanly while LKML reviewers and Sashiko see each patch's full revision history.
   - If a long-running branch already stores historical `---\nChanges in v<k>:` sections inside Git commit messages (e.g., migrated from StGit), prepend the concise `Changes in v<N>:` entries consistently and omit `--notes-json` during staging to avoid duplicate sections.
6. **Stage `v<N>` as a Fresh Top-Level Thread**:
   - Per LKML convention, post `v2+` as a new top-level thread (omit `--in-reply-to`) with `--version <N>` and `series_key "<branch>:v<N>"`.
7. **Draft Inline Replies to Previous Sashiko / LKML Reviews**:
   - Whenever `v<N>` addresses findings from upstream Sashiko (`sashiko-bot@kernel.org`) or human LKML reviewers on `v<N-1>`, stage inline ASCII reply drafts into UndineD `Drafts` via `undine` MCP `write_draft_message` with `in_reply_to="<review-message-id>"` and `append_signature=false` (never sending over SMTP).
   - `write_draft_message` automatically derives `To`, `Cc`, `Subject`, `In-Reply-To`, and `References` from the target review email.
   - Quote each finding concisely (`> `) and explain the detailed rationale, edge-case analysis, and how `v<N>` resolves it (or why a finding was deferred/declined).
   - Report the reply `draft_id` table alongside the staged `v<N>` series so the user can review and send both from the UndineD Web UI.

---

## Rate Limiting

`scripts/series_helper.py fetch-sashiko` enforces a cross-process **1 request/second** rate limit on `sashiko.dev` via `fcntl.flock` (`/tmp/kdev-sashiko-api.lock`) and `time.monotonic()`, with exponential backoff on HTTP 429 and 5xx responses. Local `undined --mcp-stdio` calls run over local STDIO and require no network rate limiting.

---

## Common Mistakes

1. **Hand-copying patch diffs into MCP tool JSON arguments**: Large diffs risk tab corruption or output truncation. Always use `scripts/series_helper.py stage` so `git format-patch` bytes flow directly to `undined --mcp-stdio`.
2. **Skipping `check-ascii` before staging**: A single em-dash (`U+2014`) in `.rst` documentation disables UndineD SideDiff and requires amending & restaging.
3. **Leaving stale StGit metadata in worktree `git-dir`**: StGit 0.19 stores state in *both* `<git-common-dir>/patches/<branch>` and `<git-dir>/patches/<branch>` plus `[branch "<branch>.stgit"]` config. Clean all of them when retiring a broken StGit branch.
4. **Running `get_maintainer.pl` without `--nogit --nogit-fallback` on large series**: Scanning full kernel git history across 20+ files can stall for minutes; pass `--nogit --nogit-fallback` for fast MAINTAINERS resolution.
5. **Embedding `---` / `Changes in vN:` inside Git commit messages**: Inject per-patch changelogs after `---` at `format-patch` staging time via `--notes-json` instead so the Git commits themselves remain clean.
6. **Ignoring `Low` local Sashiko findings**: Public `sashiko.dev` reviews every LKML post automatically; fixing valid local findings upfront avoids avoidable v2/v3 churn.
7. **Writing lengthy (> 3 line) rationales or noisy trailer edits in `Changes in v<N>:`**: Keep every `Changes in v<N>:` bullet within 3 lines describing *what changed* (code, comments, or commit-description rewrites). Omit trailer-only additions like `Cc: stable@vger.kernel.org`, and stage separate inline reply drafts via `write_draft_message` to the previous Sashiko or LKML review emails to explain *why*.
8. **Over-explaining code diffs in kernel commit messages**: Detail the problem, root cause, and fix intent, but let the patch code speak for *how* it is implemented (2-3 concise lines; avoid pasting diff code snippets or nested implementation bullets).
9. **Ordering cleanups/optimizations before bug fixes (or bundling unrelated fixes into feature series)**: Always put `Fixes:` / `Cc: stable@vger.kernel.org` bug fixes first (`1..K`) and follow-up cleanups/optimizations after (`K+1..N`) so stable backports apply cleanly; split unrelated pre-existing fixes onto a dedicated `*-fixes` branch (`--no-cover`, keeping `base-commit:` inside the `-- ` signature block).
10. **Writing untested or brute-force reproducers in tracing fix patches**: Always verify `tracefs` reproducers in QEMU on both the unpatched base kernel (`Before:`) and the patched kernel (`Expected:`), and use deterministic triggers (pure `tracefs` or `failslab` `require-start`/`require-end` stacktrace filtering) rather than fragile `fail-nth` loops.
11. **Repeating verbose background in `v2+` cover letters or omitting the previous-version lore link**: Detailed/verbose cover letters are fine for `v1` / `RFC`, but for `v2+` always link `https://lore.kernel.org/all/<prev-cover-msgid>/` and keep the cover letter focused concisely on `Changes in v<N>:` (delta from `v<N-1>`).
12. **Copying obsolete email addresses from old `Fixes:` commits into `Cc:`**: Verify active addresses before staging (e.g., use `Tom Zanussi <zanussi@kernel.org>`, never `tom.zanussi@linux.intel.com`).
13. **Spamming arch mailing lists across all patches when only one patch is treewide**: Put `linux-arch@vger.kernel.org` and arch lists in `extra_cc` only on the cover letter (`0/N`) and the specific treewide patch(es).
14. **Dropping earlier `Changes in v<k>:` history from individual patches in `v3+`**: Only the cover letter trims older changelogs (relying on the lore link); always carry forward prior `Changes in v<k>:` entries (newest first) after `---` on each individual patch unless the user explicitly asks to drop them.
15. **Ignoring cross-branch `Fixes:` skew on split stable-bound tracing fixes**: Splitting coupled `tracing` fixes per feature/file for readability is allowed (even if local Sashiko warns about bisectability), but when those patches carry different `Fixes:` tags, always trace `stable/linux-*.*.y` commit logs (including `git log --grep=<upstream-sha>` for backports) to verify the coupled patches land on the same stable branches without breaking older branches.
16. **Stripping `Signed-off-by:` from unchanged patches when bumping `vN` -> `vN+1`**: Keep existing human `Signed-off-by:` trailers intact on commits that are untouched between versions; only leave `Signed-off-by:` absent on commits whose code or commit message was authored or edited by AI.
