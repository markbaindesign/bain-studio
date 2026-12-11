---
command: ~/code/bain-studio/studio/scripts/repo-create
invoke: /repo-create
description: Provider-agnostic repo creation - GitHub or Bitbucket - plus local git wiring (init, remote, push, default branch)
tags:
- tool
---

# repo-create — Create a Repository (any provider)

Merged successor to `create-repo` (GitHub) and `bb-repo-create` (Bitbucket):
one script that creates the repo on either provider and wires the local git
repo to it - `git init` if needed, `origin` set, initial push, and (Bitbucket)
default branch set via API.

## Provider selection

- `--bb` / `--gh` force a provider
- otherwise: **private (default) → Bitbucket, `--public` → GitHub**

## Usage

```bash
repo-create                          # Bitbucket private repo named after cwd
repo-create my-tool --public         # GitHub public repo
repo-create my-repo --gh --private   # GitHub private repo
repo-create -n kf-x -w markbaindesign --branch main
repo-create my-repo --no-push        # create only, skip wiring
repo-create my-repo --clone ~/code/my-repo
repo-create --setup                  # (re)configure Bitbucket credentials
```

## Which branch becomes main

`main` is production, so repo-create never builds it from the branch you have checked out.

| Local layout | What is pushed |
|---|---|
| `main` exists | `main` as it is |
| `master` exists, no `main` | `master`, renamed to `main` |
| one branch only, any name | that branch, renamed to `main` |
| anything else (only `develop`, or `develop` plus feature branches) | nothing: it refuses, exit 2 |
| no commits yet | nothing: `HEAD` is pointed at `main` for the first commit |

`develop` and all tags are pushed alongside `main`, and your checkout stays where it was. On a
refusal the remote repo and `origin` are already set up; create `main` from the released
commit (`git branch main <commit>`) and run repo-create again.

## Credentials

- **GitHub:** `gh` CLI (already authenticated)
- **Bitbucket:** Atlassian scoped API token (app passwords disabled 2026-06-09),
  stored in `~/.config/bb-pr` - shared with [bb-pr](bb-pr.md). `BITBUCKET_USER`
  is the Atlassian account email.

## Compatibility

`bb-repo-create` remains as a thin wrapper (`repo-create --bb "$@"`) so existing
docs, muscle memory, and [scaffold-dir](../gods/hephaestus/scaffold-dir.md) step 6
keep working. The old GitHub-only `create-repo` is removed; a shell alias keeps the
name pointing here.
