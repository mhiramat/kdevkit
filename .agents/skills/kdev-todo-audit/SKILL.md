---
name: kdev-todo-audit
description: >-
  Scan all patch threads in UndineD's TODO folder (including self-authored
  patches), hydrate relevant replies via UndineD MCP, cross-check each
  bootconfig and probes series against local maintainer branches
  (bootconfig/{fixes,core,for-next}, probes/{fixes,core,for-next}, and
  origin/master), update UndineD triage tags ($cl_1-$cl_3, $cl_5), and
  evaluate unmerged patches for necessity, technical soundness, target branch
  routing, and Cc: stable eligibility. Use when asked to audit TODO against
  bootconfig/probes branches, evaluate unmerged patches in TODO, or triage
  TODO including self-authored patches.
---

# Maintainer TODO Audit & Unmerged Patch Evaluation (`kdev-todo-audit`)

## Overview

This skill performs an end-to-end maintainer audit of UndineD's `TODO` folder
for the `bootconfig` and `probes` subsystems:

1. Scans **all** patch threads in `TODO`, **including self-authored patches**
   (does not pass `exclude_from: ["self"]`).
2. Cross-checks every patch against local maintainer branches in `linux/`
   (`bootconfig/fixes`, `bootconfig/core`, `bootconfig/for-next`,
   `probes/fixes`, `probes/core`, `probes/for-next`, and `origin/master`).
3. Updates UndineD triage tags (`$cl_1` P1, `$cl_2` P2, `$cl_3` P3, `$cl_5`
   Done/Merged/Superseded) with explicit mutual exclusion.
4. Evaluates unmerged `bootconfig` and `probes` patches for **necessity,
   correctness, target branch routing, `Cc: stable` eligibility, and next
   action** (pick / request changes / wait / reject).

### Core Safety Invariants

1. **Read-Only `linux/` by Default**: Never run `stg import`, `git am`,
   `git rebase`, or modify `linux/` during the audit unless the user
   explicitly asks to pick/import patches afterward (use `kdev-stgit-import`
   when requested).
2. **Zero SMTP Transmission**: Never send email; only stage review drafts in
   UndineD if explicitly requested.
3. **Zero Deletion / Zero Folder Move**: Never delete or move messages out of
   `TODO`; mark merged, withdrawn, or superseded threads with `$cl_5`.
4. **On-Demand Hydration (`hydrate: true`)**: Hydrate uncached replies on
   actionable threads via UndineD MCP (`get_thread_context(..., hydrate=true)`
   or `get_email(..., hydrate=true)`, using `BODY.PEEK[]`) so co-maintainer
   Acks/NACKs, Sashiko reviews, withdrawals, and incremental fixes are never
   missed.
5. **Explicit Tag Mutual Exclusion**: Always pass both `add_tags` and
   `remove_tags` to `update_email_tags` so `$cl_1`, `$cl_2`, `$cl_3`, and
   `$cl_5` never overlap.

---

## 5-Step Workflow

### Step 1: Snapshot Maintainer Branches (Read-Only Git)

Collect recent commit subjects and `Link:` Message-IDs across all active
maintainer branches and `origin/master` in `linux/`:

```bash
for br in bootconfig/fixes bootconfig/core bootconfig/for-next \
          probes/fixes probes/core probes/for-next; do
  echo "=== $br ==="
  git -C linux log --format="%h %s" "origin/master..${br}" 2>/dev/null || true
  git -C linux log --grep="Link:" --format="%h %s%n%b" -n 30 "${br}" 2>/dev/null \
    | grep -E '^[0-9a-f]+ |^Link:' || true
done
```

Also note `origin/master` recent merges (e.g., last 2–3 weeks of `bootconfig`
and `probes` commits) so patches already merged upstream are recognized as
Done (`$cl_5`).

### Step 2: Scan All `TODO` Patch Threads (Including Self-Authored)

1. Call `get_user_identity()` and `list_tags(folder="TODO")` on `undine` MCP.
2. Call `list_threads` in a pagination loop **without** `exclude_from`:
   ```json
   {
     "folder": "TODO",
     "limit": 100,
     "cursor": null,
     "patches_only": true,
     "sort": "latest_date_desc"
   }
   ```
   - Omit `without_tags` for a full audit, or pass `without_tags: ["$cl_5"]`
     when auditing only active/non-done threads.
3. Categorize each thread by subsystem (`bootconfig`, `probes`
   [kprobes/uprobes/fprobe/rethook/objpool/trace_probe/ftrace-selftest], or
   `other/arch/bpf`) and mark whether it is **self-authored** (for visibility
   in the report, not exclusion).

### Step 3: Hydrate Threads & Cross-Check Branch Status

For each non-`$cl_5` (or all, in full mode) thread:

1. Call `get_thread_context(message_id=..., include_diff=false, deduplicate=true, hydrate=true)`
   (or `hydrate=false` first for huge RFC threads >20 replies, then hydrate
   key replies selectively via `get_email(..., hydrate=true)`).
2. Determine per-patch merge status against Step 1's branch snapshot:
   - **Merged (upstream / `origin/master`)** -> candidate for `$cl_5`.
   - **Picked (`bootconfig/*` or `probes/*`)** -> record exact branch and SHA;
     if **all** patches in the series are picked, mark `$cl_5`; if **partially
     picked** (e.g., fixes picked to `probes/fixes`, cleanups remaining for
     `probes/for-next`), list picked vs remaining patches explicitly.
   - **Superseded / Withdrawn / NACKed** -> mark `$cl_5` with reason.
   - **Unmerged (Active)** -> proceed to Step 4 evaluation.
3. Update UndineD priority/status tags (`$cl_1`, `$cl_2`, `$cl_3`, `$cl_5`)
   using `update_email_tags` (respecting `scope="message"` for mixed-version
   threads and leaving `folder` unset for cross-folder propagation).

### Step 4: Evaluate Unmerged `bootconfig` & `probes` Patches

For each unmerged `bootconfig` and `probes` patch/series (prioritizing P1/P2;
skip deep diff review on early RFCs or arch-tree-owned patches unless asked):

1. **Necessity & Scope Check**:
   - Does the patch fix a real bug, UAF, race, build/install defect, or
     genuine usability gap—or is it unnecessary churn / wrong abstraction /
     belonging to another subsystem (e.g., BPF-side vs uprobes)?
2. **Technical Diff Review**:
   - Inspect the full patch diff (`get_email(message_id=..., include_diff=true)`
     or `export_thread_mbox` into `/tmp/`).
   - For non-trivial kernel C patches (especially P1/P2), run a read-only
     technical review following `linux-sashiko-review` (using parallel
     `research` subagents when auditing 2+ series) checking locking, RCU/SRCU
     lifetimes, error paths, arch/IBT constraints, and regression risk.
3. **Routing & Action Verdict**:
   Assign one concrete verdict per unmerged patch/series:
   - **Pick -> `bootconfig/fixes` / `probes/fixes`** (note `Fixes:` and
     whether `Cc: stable@vger.kernel.org` is warranted for crash/UAF/leak).
   - **Pick -> `bootconfig/core` / `probes/core` / `probes/for-next`**
     (enhancements, cleanups, non-urgent tool/test improvements).
   - **Request Changes / Reply** (good idea, needs implementation changes;
     summarize exact review points).
   - **Hold / Wait** (waiting for co-maintainer, arch tree, or vN+1).
   - **Drop / Reject** (unnecessary, wrong approach, or already solved).

### Step 5: Present Structured Audit Report

Present a concise, actionable report separated into:
1. **Bootconfig — Unmerged Patches Evaluation** (table: Priority/Tag |
   Self/External | Subject & Message-ID | Branch Status | Evaluation &
   Recommended Target/Action).
2. **Probes — Unmerged Patches Evaluation** (same columns, highlighting
   partial pickups and P1/P2 review findings).
3. **Newly Marked Done / Already Picked (`$cl_5`)** (compact list with
   branch/SHA or withdrawal/supersede reason).
4. **Other / Non-Target Threads in `TODO`** (brief 1-line notes for arch/BPF
   or RFC threads so nothing is silently dropped).
5. Offer concrete next actions (e.g., importing approved picks via
   `kdev-stgit-import` or staging review drafts in UndineD).
