# Project Context and Decisions

Read the root [CONTEXT.md](../../CONTEXT.md) before exploring a feature. It holds the
product vocabulary and explains what this repository owns. Use its terms in code,
tests, issues, and explanations. Keep detailed feature behavior in its existing guide.

This is a single-context repository: one root context document is enough.

## Decision Records

Read relevant files under `docs/adr/` when that directory exists. Its absence is normal;
do not create empty placeholders or stop work because it is missing.

An ADR is a short, committed Architecture Decision Record, not an issue or a task list.
Create one when an agreed decision has lasting tradeoffs, such as where a transaction
belongs or how a client/server interface evolves. Small implementation choices do not need one.

Use the next available `NNNN-short-title.md` filename. Include a title, date, status
(`Proposed`, `Accepted`, or `Superseded`), problem, decision, consequences, and links to
the issue and related records. A proposed decision remains proposed until approved.
Do not present a newly inferred reason as a historical decision.

If a change conflicts with an accepted ADR, explain the conflict and seek a decision.
Keep the old record and link its replacement when a decision is superseded.
`domain-modeling` can help refine vocabulary and decisions; the same work can be done
without that skill. Update the relevant document with the code rather than keeping chat-only rules.
