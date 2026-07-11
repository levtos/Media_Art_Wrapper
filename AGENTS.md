# AGENTS.md - Media Art Wrapper

## GitLab Workflow

- GitLab project `ha-platform/control` is the central workflow truth.
- Relevant work requires a GitLab issue in `ha-platform/control`.
- Before work starts, read the issue description and all issue notes.
- Document current state, decisions, scope changes, tests, commits, merge requests, blockers, and completion in the issue.
- Code changes happen in this GitLab repository. `origin` must point to GitLab.
- GitHub is only the public distribution and HACS mirror. Do not develop directly on GitHub and do not push manually to GitHub.
- Plane and Forgejo are historical sources only and are not used for active work.
- Full rules live in `ha-platform/control/AGENTS.md`, `ha-platform/control/CLAUDE.md`, and `ha-platform/control/docs/workflow/`.

## Safety

- Do not put secrets in issues, commits, logs, or reports.
- Do not touch production Home Assistant systems without explicit approval.
- No admin, delete, runner, or bulk actions without explicit approval.

## Repo Context

- Read `CLAUDE.md` in this repository for module context before implementation work.
- Use the `einhornzentrale` Home Assistant MCP server for HA context. Do not use `haos_benni`.
- Current status: no active extraction task. Media Art Wrapper is planned as a new standalone module, not as a Toolbox extraction.
- Roadmap reference: `einhornzentrale/docs/roadmap.md` phase 3.

## Build Guidance

When implementation starts:

- Use `LASTENHEFT.md` in this repository as the functional source.
- Use `bennis_toolbox/modules/benni_core_user_state/` or `bennis_toolbox/modules/benni_core_presence_state/` as structural patterns.
- Use a standalone domain such as `media_art_wrapper`.
- Consume foundation sensors such as `sensor.benni_core_*` through Home Assistant entities and attributes.

## Anti-Patterns

- No cross-module imports.
- No Lastenheft consolidation into this repo.
- No direct media-player switching from logic; keep decision/apply separation.
