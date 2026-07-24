# CLAUDE.md — Media Art Wrapper (MAW)

## GitLab Workflow

- GitLab project `ha-platform/control` is the central workflow truth.
- Relevant work requires a GitLab issue in `ha-platform/control`.
- Before work starts, read the issue description and all issue notes.
- Document current state, decisions, scope changes, tests, commits, merge requests, blockers, and completion in the issue.
- Code changes happen in this GitLab repository. `origin` must point to GitLab.
- GitHub is only the public distribution and HACS mirror. Do not develop directly on GitHub and do not push manually to GitHub.
- Plane and Forgejo are historical sources only and are not used for active work.
- Full rules live in `ha-platform/control/AGENTS.md`, `ha-platform/control/CLAUDE.md`, and `ha-platform/control/docs/workflow/`.
- Repo-specific implementation rules for Codex and other agents are in `AGENTS.md`.

## Project-Memory Bootstrap

- Before significant work, read the matching GitLab issue description and all notes, then `ha-platform/control/docs/workflow/README.md`, its linked workflow documents, and relevant `ha-platform/control` wiki pages.
- GitLab is the workflow truth. GitHub is only the distribution/HACS mirror; do not develop there directly. Plane is frozen historical context, and Forgejo is out of service.
- Stay inside the decided issue scope: no side quests and no overwriting foreign branches or dirty worktrees.
- Use the smallest sufficient verification for the risk tier. Stable changes to behavior, contracts, operations, or rules belong in the wiki; use live evidence when runtime behavior must be proved. Completion notes must document wiki impact, verification/tests, release state where applicable, and required live evidence.

## Safety

- Do not put secrets in issues, commits, logs, or reports.
- Do not touch production Home Assistant systems without explicit approval.
- No admin, delete, runner, or bulk actions without explicit approval.

**Status:** Eigenständige Repo mit eigenem LASTENHEFT.md. **In bennis_toolbox aktuell als STUB markiert** — wird hier eigenständig neu konzipiert/gebaut. Kein Extraction-Modus wie bei anderen.
**Toolbox-Modul-ID (alt):** `maw` (Status STUB)
**Letzte Aktualisierung:** 2026-05-27

---

## Was ist dieses Modul

Media-Artwork-Fallback für Mediaplayer (HomePods, Apple TV, etc.) — wenn die native Quelle kein Cover liefert (oder ein veraltetes), sucht das Modul Provider-Alternativen. Plus optional ein "Combined Mediaplayer" als Aggregator/Control-Proxy.

**Lastenheft:** `LASTENHEFT.md` im Repo (eigene Spec, kein Modul-Lastenheft in `einhornzentrale/docs/lastenhefte/reviewed/`).

**Aus dem Handoff (einhornzentrale):**
- `media_art_fallback`: Artwork-Fallback für einzelne Quellen mit Guards (Track-Key, Artwork-Fingerprint, Generation/Stale-Task-Guard)
- `combined_media_player`: aktive Quelle bestimmen, Controls routen, Artwork nur nativ oder über media_art_fallback
- Kein Cross-Modul-Import, Kommunikation nur über HA-Entities/Attribute

## Architektur-Kontext

Eigene HACS-Custom-Integration. Foundation (3 Herzen) konsumiert dieses Modul nicht, aber Aggregat-Module (`benni_media_context`) ggf. schon.

**Pendant-Briefings:**
- `bennis_toolbox/CLAUDE.md` — Foundation + Pattern für neue Module
- `einhornzentrale/CLAUDE.md` — Cut-Over-Status

## Aktueller Stand

- Code im Repo: alt (vor Toolbox-Aufnahme), enthält `music_assistant_provider/`, `reference stash/`
- In Toolbox: nur Stub
- Plan laut Handoff: in eigenständigem Toolbox-Modul neu konzipieren — gilt jetzt als "eigenes Repo statt Toolbox-Submodul"

## Codex-Aufgabe

**Aktuell: keine Extraction nötig**, weil kein produktiver Code in Toolbox existiert. Modul wird **neu gebaut** wenn Aggregat-Modul-Phase beginnt (siehe `einhornzentrale/docs/roadmap.md` Phase 3).

Wenn der Bau beginnt: Pattern wie `bennis_toolbox/modules/benni_core_user_state/` übernehmen.

## UX-Frontend-Standard (verbindlich)

Für jede UX-/Frontend-Arbeit gilt der verbindliche, fleet-weite UX-, Technologie- und
Designstandard. Kanonische Quelle: ADR `ha-platform/control:docs/adr/0001-ux-frontend-standard.md`
(Issue `control#58`). Kurzform: Svelte 5 · Vite · TypeScript · Bits UI · shadcn-svelte ·
Tailwind · CSS Custom Properties · Lucide; Design "Graphite Dark – semantic accent system";
zentrale UX = statisches Bundle + dünnes UX-Gateway (primär HA-Ingress); versionierte/typisierte
Contracts. Details und Abweichungsprozess: `docs/ux-frontend-standard.md` und das ADR. Bestehende
Regeln werden dadurch ergänzt, nie überschrieben oder entfernt.
