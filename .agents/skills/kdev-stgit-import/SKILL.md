---
name: kdev-stgit-import
description: >-
  Import a Linux kernel patch or patch series identified by Message-ID into a
  target StGit branch under linux/ following the maintainer importpatch.sh
  workflow. Fetches the thread and collects reply trailers via UndineD MCP
  (get_thread_context with hydrate=true, export_thread_mbox with
  patches_only=true; or b4 fallback), handles StGit 0.19 linked-worktree
  metadata hygiene, imports via stg import -M for clean subject-based patch
  names, inserts the canonical lore.kernel.org Link: trailer before existing
  trailers, and applies optional --ack / --add trailers plus stg edit --sign.
  Use when asked to import or pick a patch by Message-ID into an StGit branch
  (e.g., probes/core, probes/fixes, bootconfig/fixes).
---

# Linux Kernel StGit Patch Importer (`kdev-stgit-import`)

## Overview

This skill imports a single Linux kernel patch—or a multi-patch series—identified by its email `Message-ID` into an initialized StGit branch in `linux/`, reproducing the maintainer `importpatch.sh` workflow safely inside `kdevkit`'s git-worktree workspace.

### Core Safety Invariants

1. **Clean Working Tree Required**: Never import into a dirty `linux/` tree. Check `git -C linux status -sb` first and abort if uncommitted changes exist.
2. **Collect Thread Trailers Before Import**: Always hydrate and inspect the thread (`get_thread_context(hydrate=true)`) and export via `export_thread_mbox(patches_only=true)` (or `b4 am`) so co-maintainer `Acked-by:`, `Reviewed-by:`, and `Tested-by:` replies are preserved automatically.
3. **Preserve Upstream Commit Content**: Never rewrite the author, author date, subject, or commit message body unless the user explicitly requests edits. Only insert `Link:`, optional user-requested trailers (`--add` / `--ack`), and the maintainer `Signed-off-by:` (`stg edit --sign`).
4. **Zero `linux/` Tree Pollution**: Keep exported mbox files and temporary templates under `/tmp/` and remove temporary mbox files once the import is verified.
5. **No Implicit Push, Email, or Tag Mutation**: Never run `git push`, send email, or modify UndineD tags (`$cl_5`) unless the user explicitly asks.

---

## Dependencies & Helper Script

- **UndineD MCP Server (`undine`)**: `get_thread_context` and `export_thread_mbox` (primary source for locally synced kernel mailing list threads).
- **Optional Fallback**: `b4 am` when the `Message-ID` is not present in UndineD's local database.
- **Bundled Helper**: [`scripts/stgit_import_mbox.py`](./scripts/stgit_import_mbox.py) (pure Python 3 stdlib, zero external dependencies).
- **Host Tools**: `stg` (StGit), `git`, and optionally `getlkmllink.sh` (falls back to `curl` against `https://lkml.kernel.org/r/<mid>` and then `https://lore.kernel.org/r/<mid>`).

---

## 4-Step Workflow

### Step 1: Fetch Thread Context & Export Mbox

1. Call UndineD MCP `get_thread_context` to inspect the patch and all replies (including uncached IMAP replies that may hold `Acked-by:` / `Reviewed-by:` / `NACK`):
   ```json
   {
     "message_id": "<MESSAGE_ID>",
     "hydrate": true,
     "include_diff": false,
     "deduplicate": true
   }
   ```
   - Check the replies for any blocking NACKs, newer revisions (`vN+1`), or reviewer trailers. If a clear blocker or newer version exists that the user did not mention, pause and confirm before importing.
2. Export the patch (or ordered patch series with collected thread trailers) to a temporary mbox via UndineD MCP `export_thread_mbox`:
   ```json
   {
     "message_id": "<MESSAGE_ID>",
     "patches_only": true
   }
   ```
   Record the returned `mbox_path` (e.g., `/tmp/undined-export-XXXX.mbx`) and `patch_count`.
3. **Fallback when UndineD does not have the message**:
   If `export_thread_mbox` reports the message is not found in UndineD, fetch it with `b4` into `/tmp/`:
   ```bash
   b4 am -o /tmp "<MESSAGE_ID>"
   ```
   and use the resulting `/tmp/*.mbx` file.

---

### Step 2: Preview / Preflight (Optional `--dry-run`)

Before mutating `linux/` (especially for multi-patch series or when switching branches), you can validate branch state, worktree hygiene, and resolved `Link:` URLs with `--dry-run`:

```bash
.agents/skills/kdev-stgit-import/scripts/stgit_import_mbox.py \
  --repo linux \
  --branch "<TARGET_STGIT_BRANCH>" \
  --mbox "<MBOX_PATH>" \
  --dry-run --json
```

Omit `--branch` to target the currently checked-out StGit branch in `linux/`.

---

### Step 3: Import into StGit with `importpatch.sh` Post-Processing

Run [`scripts/stgit_import_mbox.py`](./scripts/stgit_import_mbox.py):

```bash
.agents/skills/kdev-stgit-import/scripts/stgit_import_mbox.py \
  --repo linux \
  --branch "<TARGET_STGIT_BRANCH>" \
  --mbox "<MBOX_PATH>" \
  --json
```

#### Supported Options (Mirroring `importpatch.sh`)

| Flag | Behavior |
| :--- | :--- |
| `--repo <path>` | Kernel Git/StGit repository path (default: `linux`). |
| `--branch <name>` | Target StGit branch; switches via `stg branch <name>` if different from `HEAD`. |
| `--mbox <path>` | Exported mbox file (single or multi-patch) or raw `.eml` file. |
| `--ack` | Also run `stg edit --ack` on each imported patch. |
| `--add "<Trailer>"` | Append an extra trailer line (repeatable, e.g., `--add "Reviewed-by: ..."`). |
| `--reject` | Pass `--reject` to `stg import -M` to leave rejected hunks in `*.rej` files. |
| `--no-sign` | Skip `stg edit --sign` (default runs `stg edit --sign`). |
| `--no-link` | Skip resolving/inserting `Link:`. |
| `--link-override <url>` | Override `Link:` URL (single-patch mbox only). |
| `--dry-run` | Validate repo, branch, and links without modifying Git/StGit. |

#### What the Helper Handles Automatically

1. **StGit 0.19 Linked-Worktree Fix**:
   When `linux/` is a linked `git worktree` (e.g., created from `/home/mhiramat/ksrc/linux`) and a branch was originally initialized in the main repository, `$(git rev-parse --git-dir)/patches/<branch>/patches` (and `applied`/`unapplied`/`hidden`) may be missing, causing `stg import` to fail with `Errno 2: No such file or directory`. The script creates `<git-dir>/patches/<branch>/patches` and copies missing `applied`/`unapplied`/`hidden` state files from `<git-common-dir>/patches/<branch>/` (or initializes them empty) automatically before importing.
2. **Clean Subject-Based Patch Names (`stg import -M`)**:
   Splits the mbox into one message per patch and imports each with `stg import -M`, so StGit parses the `From ` mbox envelope cleanly and generates readable patch names from each commit subject (e.g., `uprobes-use-flexible-array-for`) instead of naming patches after temporary filenames like `undined-export-12345.mbx`.
3. **Per-Patch `Link:` Resolution & Trailer Formatting**:
   For each patch, extracts its `Message-ID`, resolves the canonical `lore.kernel.org` URL via `getlkmllink.sh` (or `curl -Ls -o /dev/null -w '%{url_effective}' https://lkml.kernel.org/r/<mid>` stripping trailing `T/#u`), and inserts:
   ```text
   Link: https://lore.kernel.org/all/<message-id>/

   Signed-off-by: ...
   ```
   immediately before the first trailer matching `^(Signed-off-by|Suggested-by|Acked-by|Link|Cc|Fixes|Reported-by|Reviewed-by|Tested-by|Assisted-by):` (skipping insertion if that exact `Link:` is already present).
4. **Idempotent Sign-off**:
   Runs `stg edit --sign` (and `--ack` if requested), preserving author/date and all collected thread trailers.

---

### Step 4: Verify & Clean Up

1. Verify the StGit stack and newly imported commit(s):
   ```bash
   cd linux && stg series --all && git log -n <N> --format=fuller --stat && git status -sb
   ```
2. Remove the temporary exported mbox file:
   ```bash
   rm -f "<MBOX_PATH>"
   ```
3. Report concisely to the user:
   - Target branch, StGit patch name(s), commit SHA(s), subject(s), Author/Date, and final trailer block (explicitly noting any reply trailers such as `Acked-by:` collected from the thread).
   - If the user also wants the UndineD thread marked as Done (`$cl_5`), follow `kdev-patch-triage` (`update_email_tags` removing `$cl_1`–`$cl_3` and adding `$cl_5`) only upon request.

---

## Common Mistakes

1. **Passing a temp file directly to `stg import -m <tmpfile>`**: StGit names the patch after `<tmpfile>` (e.g., `undined-export-3928259143.mbx`) instead of the commit subject. Always use `stgit_import_mbox.py` (which uses `stg import -M`).
2. **Hitting `Errno 2` on `patches/<branch>/patches` in a git worktree**: StGit 0.19 looks under the worktree's `git-dir`, not `git-common-dir`. Let `stgit_import_mbox.py` create `<git-dir>/patches/<branch>/patches` automatically.
3. **Skipping `get_thread_context(hydrate=true)` before `export_thread_mbox`**: Unhydrated IMAP replies may contain `Acked-by:` / `Reviewed-by:` tags or a NACK that would otherwise be missed.
4. **Importing a multi-patch mbox with a single `Link:`**: Each patch in a series has its own `Message-ID`; `stgit_import_mbox.py` splits the mbox and resolves a separate `Link:` per patch.
5. **Leaving temporary mbox files behind**: Always delete `/tmp/undined-export-*.mbx` after verifying the import.
