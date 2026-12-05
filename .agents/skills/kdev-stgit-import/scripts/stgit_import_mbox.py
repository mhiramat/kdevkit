#!/usr/bin/env python3
"""Import patch(es) from an mbox or raw email into a Linux kernel StGit branch.

Mirrors the maintainer importpatch.sh workflow for kdevkit worktrees:
  1. Verifies the target StGit branch and working tree cleanliness.
  2. Ensures StGit 0.19's worktree patch directory exists:
     <git-dir>/patches/<branch>/patches
  3. Splits mbox messages (or wraps a single raw email) and imports each patch
     via `stg import -M` so StGit derives clean patch names from commit
     subjects.
  4. Resolves each patch's canonical lore.kernel.org `Link:` URL via
     `getlkmllink.sh` (or `curl` against `https://lkml.kernel.org/r/<mid>`)
     and inserts `Link: <URL>` + a blank line before the first trailer line.
  5. Applies optional `--add` trailers, optional `--ack`, and `stg edit --sign`.
"""

from __future__ import annotations

import argparse
import email
import email.header
import email.message
import json
import mailbox
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TRAILER_RE = re.compile(
    r"^(Signed-off-by|Suggested-by|Acked-by|Link|Cc|Fixes|"
    r"Reported-by|Reviewed-by|Tested-by|Assisted-by):"
)


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=True,
        check=check,
    )


def decode_header_value(raw: str | None) -> str:
    if not raw:
        return ""
    parts = email.header.decode_header(raw)
    out: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            out.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            out.append(chunk)
    return " ".join("".join(out).split())


def extract_message_id(msg: email.message.Message) -> str:
    raw = msg.get("Message-ID") or msg.get("Message-Id") or ""
    cleaned = "".join(raw.split()).strip("<>")
    return cleaned


def load_messages(path: Path) -> list[email.message.Message]:
    raw = path.read_bytes()
    if raw.startswith(b"From "):
        mbox = mailbox.mbox(str(path), create=False)
        try:
            msgs = list(mbox)
        finally:
            mbox.close()
        return msgs

    msg = email.message_from_bytes(raw)
    if not msg.keys():
        return []
    return [msg]


def resolve_lore_link(message_id: str) -> str:
    if not message_id:
        return ""

    getlkmllink = shutil.which("getlkmllink.sh")
    if getlkmllink:
        res = run_cmd([getlkmllink, message_id], check=False)
        url = res.stdout.strip()
        if res.returncode == 0 and url:
            return url

    curl = shutil.which("curl")
    if curl:
        res = run_cmd(
            [
                curl,
                "-Ls",
                "-o",
                os.devnull,
                "-w",
                "%{url_effective}",
                f"https://lkml.kernel.org/r/{message_id}",
            ],
            check=False,
        )
        url = res.stdout.strip()
        if res.returncode == 0 and url:
            if url.endswith("T/#u"):
                url = url[: -len("T/#u")]
            return url

    return f"https://lore.kernel.org/r/{message_id}"


def edit_template_text(
    template: str,
    link_url: str | None,
    extra_trailers: list[str],
) -> tuple[str, bool]:
    """Apply importpatch.sh Link: and --add transformations to an stg template."""
    lines: list[str] = []
    for line in template.splitlines():
        if line == "---":
            break
        lines.append(line)

    # Strip trailing blank lines before trailer processing
    while lines and lines[-1] == "":
        lines.pop()

    changed = False
    link_line = f"Link: {link_url}" if link_url else None
    has_exact_link = bool(link_line and any(l.strip() == link_line for l in lines))

    out_lines: list[str] = []
    link_inserted = False

    for line in lines:
        if (
            link_line
            and not has_exact_link
            and not link_inserted
            and TRAILER_RE.match(line)
        ):
            out_lines.append(link_line)
            out_lines.append("")
            link_inserted = True
            changed = True
        out_lines.append(line)

    if link_line and not has_exact_link and not link_inserted:
        if out_lines and out_lines[-1] != "":
            out_lines.append("")
        out_lines.append(link_line)
        changed = True

    for trailer in extra_trailers:
        t = trailer.strip()
        if not t:
            continue
        if any(l.strip() == t for l in out_lines):
            continue
        if out_lines and not TRAILER_RE.match(out_lines[-1]) and out_lines[-1] != "":
            out_lines.append("")
        out_lines.append(t)
        changed = True

    result = "\n".join(out_lines) + "\n"
    return result, changed


def ensure_stgit_branch(repo: Path, target_branch: str | None, dry_run: bool) -> str:
    if not shutil.which("stg"):
        raise RuntimeError("StGit (`stg`) is not installed or not in PATH.")

    status = run_cmd(["git", "status", "--porcelain"], cwd=repo)
    if status.stdout.strip():
        raise RuntimeError(
            "Working tree in repo is not clean; commit, refresh, or stash changes first:\n"
            + status.stdout.strip()
        )

    cur_res = run_cmd(["git", "symbolic-ref", "--short", "HEAD"], cwd=repo, check=False)
    if cur_res.returncode != 0:
        raise RuntimeError("Repository HEAD is detached; checkout an StGit branch first.")
    current_branch = cur_res.stdout.strip()

    branch = target_branch or current_branch

    fmt = run_cmd(
        ["git", "config", "--get", f"branch.{branch}.stgit.stackformatversion"],
        cwd=repo,
        check=False,
    )
    if fmt.returncode != 0 or not fmt.stdout.strip():
        raise RuntimeError(
            f"Branch '{branch}' is not an initialized StGit branch "
            f"(missing branch.{branch}.stgit.stackformatversion)."
        )

    if branch != current_branch:
        if dry_run:
            print(f"[dry-run] Would switch StGit branch: {current_branch} -> {branch}", file=sys.stderr)
        else:
            res = run_cmd(["stg", "branch", branch], cwd=repo, check=False)
            if res.returncode != 0:
                raise RuntimeError(
                    f"Failed to switch to StGit branch '{branch}': {res.stderr or res.stdout}"
                )

    git_dir_res = run_cmd(["git", "rev-parse", "--git-dir"], cwd=repo)
    git_dir = Path(git_dir_res.stdout.strip())
    if not git_dir.is_absolute():
        git_dir = (repo / git_dir).resolve()

    common_dir_res = run_cmd(["git", "rev-parse", "--git-common-dir"], cwd=repo)
    common_dir = Path(common_dir_res.stdout.strip())
    if not common_dir.is_absolute():
        common_dir = (repo / common_dir).resolve()

    branch_dir = git_dir / "patches" / branch
    common_branch_dir = common_dir / "patches" / branch
    patches_dir = branch_dir / "patches"

    if not patches_dir.exists():
        if dry_run:
            print(f"[dry-run] Would create missing StGit worktree dir: {patches_dir}", file=sys.stderr)
        else:
            patches_dir.mkdir(parents=True, exist_ok=True)

    for state_file in ("applied", "unapplied", "hidden"):
        dest = branch_dir / state_file
        if not dest.exists():
            src = common_branch_dir / state_file
            if dry_run:
                action = f"copy from {src}" if src.exists() else "create empty"
                print(f"[dry-run] Would {action} StGit state file: {dest}", file=sys.stderr)
            else:
                branch_dir.mkdir(parents=True, exist_ok=True)
                if src.exists():
                    shutil.copyfile(src, dest)
                else:
                    dest.write_text("", encoding="utf-8")

    return branch


def write_single_mbox(msg: email.message.Message, dest: Path) -> None:
    mbox = mailbox.mbox(str(dest), create=True)
    try:
        mbox.add(msg)
        mbox.flush()
    finally:
        mbox.close()


def import_messages(args: argparse.Namespace) -> dict:
    repo = Path(args.repo).resolve()
    mbox_path = Path(args.mbox).resolve()

    if not repo.is_dir():
        raise RuntimeError(f"Repository directory does not exist: {repo}")
    if not mbox_path.is_file():
        raise RuntimeError(f"Mbox/email file does not exist: {mbox_path}")

    messages = load_messages(mbox_path)
    if not messages:
        raise RuntimeError(f"No email messages found in {mbox_path}")

    if args.link_override and len(messages) != 1:
        raise RuntimeError("--link-override can only be used with a single-patch mbox.")

    branch = ensure_stgit_branch(repo, args.branch, args.dry_run)

    plan: list[dict] = []
    for idx, msg in enumerate(messages, start=1):
        mid = extract_message_id(msg)
        subject = decode_header_value(msg.get("Subject"))
        if args.no_link:
            link_url = ""
        elif args.link_override:
            link_url = args.link_override.strip()
        else:
            link_url = resolve_lore_link(mid)

        plan.append(
            {
                "index": idx,
                "message_id": mid,
                "subject": subject,
                "link": link_url,
            }
        )

    if args.dry_run:
        return {
            "dry_run": True,
            "repo": str(repo),
            "branch": branch,
            "patch_count": len(plan),
            "patches": plan,
            "options": {
                "ack": args.ack,
                "sign": not args.no_sign,
                "reject": args.reject,
                "add": args.add,
            },
        }

    imported: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="kdev-stg-import-") as tmpdir_str:
        tmpdir = Path(tmpdir_str)
        for item, msg in zip(plan, messages):
            single_mbox = tmpdir / f"patch-{item['index']:04d}.mbx"
            write_single_mbox(msg, single_mbox)

            import_cmd = ["stg", "import", "-M"]
            if args.reject:
                import_cmd.append("--reject")
            import_cmd.append(str(single_mbox))

            res = run_cmd(import_cmd, cwd=repo, check=False)
            if res.returncode != 0:
                raise RuntimeError(
                    f"stg import failed on patch #{item['index']} ({item['subject']}):\n"
                    f"{res.stdout}{res.stderr}"
                )

            top_patch = run_cmd(["stg", "top"], cwd=repo).stdout.strip()

            tmpl_in = tmpdir / f"tmpl-in-{item['index']:04d}.txt"
            tmpl_out = tmpdir / f"tmpl-out-{item['index']:04d}.txt"
            run_cmd(["stg", "edit", f"--save-template={tmpl_in}"], cwd=repo)
            original_tmpl = tmpl_in.read_text(encoding="utf-8")

            updated_tmpl, changed = edit_template_text(
                original_tmpl,
                item["link"] or None,
                args.add,
            )
            if changed:
                tmpl_out.write_text(updated_tmpl, encoding="utf-8")
                edit_res = run_cmd(["stg", "edit", "--file", str(tmpl_out)], cwd=repo, check=False)
                if edit_res.returncode != 0:
                    raise RuntimeError(
                        f"stg edit --file failed on patch '{top_patch}':\n"
                        f"{edit_res.stdout}{edit_res.stderr}"
                    )

            if args.ack:
                ack_res = run_cmd(["stg", "edit", "--ack"], cwd=repo, check=False)
                if ack_res.returncode != 0:
                    raise RuntimeError(
                        f"stg edit --ack failed on patch '{top_patch}':\n"
                        f"{ack_res.stdout}{ack_res.stderr}"
                    )

            if not args.no_sign:
                sign_res = run_cmd(["stg", "edit", "--sign"], cwd=repo, check=False)
                if sign_res.returncode != 0:
                    raise RuntimeError(
                        f"stg edit --sign failed on patch '{top_patch}':\n"
                        f"{sign_res.stdout}{sign_res.stderr}"
                    )

            commit_sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
            commit_msg = run_cmd(["git", "log", "-1", "--format=%B", "HEAD"], cwd=repo).stdout.strip()

            imported.append(
                {
                    "index": item["index"],
                    "patch_name": top_patch,
                    "commit": commit_sha,
                    "message_id": item["message_id"],
                    "subject": item["subject"],
                    "link": item["link"],
                    "message": commit_msg,
                }
            )

    return {
        "dry_run": False,
        "repo": str(repo),
        "branch": branch,
        "patch_count": len(imported),
        "patches": imported,
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import an mbox or raw email into a Linux kernel StGit branch with Link: and Signed-off-by:."
    )
    parser.add_argument("--repo", default="linux", help="Path to kernel git/StGit repo (default: linux)")
    parser.add_argument("--branch", default=None, help="Target StGit branch (default: current checked-out branch)")
    parser.add_argument("--mbox", required=True, help="Path to exported mbox or single raw email file")
    parser.add_argument("--ack", action="store_true", help="Also run `stg edit --ack` on each imported patch")
    parser.add_argument(
        "--add",
        action="append",
        default=[],
        help="Additional trailer line to append (repeatable, e.g. --add 'Reviewed-by: ...')",
    )
    parser.add_argument("--reject", action="store_true", help="Pass --reject to `stg import`")
    parser.add_argument("--no-sign", action="store_true", help="Skip `stg edit --sign`")
    parser.add_argument("--no-link", action="store_true", help="Skip resolving and inserting `Link:`")
    parser.add_argument("--link-override", default=None, help="Override `Link:` URL (single-patch only)")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print plan without modifying repo")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON summary")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    try:
        result = import_messages(args)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        mode = "DRY RUN" if result["dry_run"] else "IMPORTED"
        print(f"[{mode}] branch={result['branch']} count={result['patch_count']}")
        for p in result["patches"]:
            if result["dry_run"]:
                print(f"  #{p['index']}: {p['subject']} -> Link: {p['link']}")
            else:
                print(
                    f"  #{p['index']}: {p['patch_name']} ({p['commit'][:12]}) "
                    f"{p['subject']} | Link: {p['link']}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
