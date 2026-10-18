---
name: plan-and-document
description: Use this skill whenever the user proposes a change to this project — a new feature, a business rule, a tech/architecture decision ("let's use X", "switch to Y", "add Z"), a data model change, or anything that would touch a file in documentation/. Ask clarifying questions before writing any code or docs, then update the relevant documentation/ file(s) per CLAUDE.md's table. Trigger on requests that change how the app works, is built, or is structured — even short ones like "I want to add a wishlist" or "let's use Postgres instead" — not just requests that explicitly ask for planning or documentation.
---

# Plan and Document

## Why

Requests like "I want to use Postgres in Docker" or "add a wishlist feature" read as final decisions but usually hide unresolved choices: how much to build now, which tradeoffs matter, what's explicitly out of scope. Building immediately risks doing the wrong thing, redoing it, or drifting from a choice already recorded in `documentation/decisions.md`. Asking first keeps the docs — and the code, once it exists — an accurate record of what the user actually wants, and avoids throwaway work.

## When this applies

Any request that would change something `documentation/` is meant to track: a feature or user-facing behavior, a DB table/column/business rule, a tech or library choice, folder/architecture structure. Small, fully-specified edits (fix this typo, change this validation message to exactly X) don't need the full interview — use judgment on how much is actually ambiguous.

## Steps

1. **Read before asking.** Skim the `documentation/*.md` files (and relevant code, if it exists) that relate to the request. Don't ask something the docs already answer, and use what they already say as the baseline for your questions.

2. **Ask clarifying questions with AskUserQuestion.** Prefer several small, concrete questions over one broad one. Good targets: how much to build now vs. later, tradeoffs the docs already flag, workflow/UX details `features.md` would need to record, shape of new data. Give each question a recommended default so the user can move fast if they don't have a strong preference.

3. **Respect the scope the user gives back exactly.** If they narrow it to "docs only" or "just X, not Y," don't quietly do more than that — confirm again before expanding scope later.

4. **Update the docs in the same step as the decision**, routed per CLAUDE.md's table:
   - Folder structure, environments, request flow → `architecture.md`
   - DB tables, columns, relationships, business rules → `data-model.md`
   - Tech/library choice → `decisions.md` — state what it was chosen over and why, matching that file's existing style
   - User-facing behavior, validation rules → `features.md`
   - Anything explicitly deferred, ruled out, or still just a possibility → `ideas.md`

5. **Move resolved ideas out of `ideas.md`.** If a change turns something that was listed in `ideas.md` into an actual decision, remove or rewrite that entry rather than leaving a stale duplicate — the decision now lives in `decisions.md`/`data-model.md`/`architecture.md` instead.
