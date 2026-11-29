# Agent-Assisted Workflow

The repository's instructions work with any assistant. The ask-matt skills, when installed,
offer shortcuts through this workflow; they are not runtime or development dependencies.
Local skill availability varies by assistant and machine. Check it rather than assuming
that a slash command exists, and follow the plain-English steps when it does not.

| Situation | Optional skill | Equivalent action |
| --- | --- | --- |
| Unsure where to start | `ask-matt` | Choose planning, debugging, implementation, or review based on the task. |
| Requirements need agreement | `grill-with-docs` | Read the code and issue, resolve important questions, and record agreed terms/decisions. |
| Large change spans sessions | `to-spec`, `to-tickets` | Write acceptance criteria and split work into linked, independently testable issues. |
| A defect needs investigation | `diagnosing-bugs` | Reproduce it with a failing check before choosing a fix. |
| Implementing agreed behavior | `implement`, `tdd` | Add a focused failing test, make it pass, and simplify without changing other behavior. |
| Reviewing changes | `code-review` | Compare the diff against the issue and repository conventions; prioritize risks and missing tests. |

## Working Sequence

1. Read AGENTS.md, the issue, project context, and the guides relevant to the change.
2. Inspect the existing implementation and choose verification from the development guide.
3. Clarify material decisions; skip elaborate specifications for a small, understood fix.
4. Make a focused change and add tests at the affected interface.
5. Run relevant checks, then review the complete diff for regressions and sensitive data.
6. Report what changed, what passed, and any failures or unverified assumptions. Await approval
   for commits, publication, issue updates, or deployment unless explicitly authorized already.

An installed skill may end with "commit", "publish", "assign", or "close". Treat that as a
proposed next action subject to AGENTS.md, not automatic authorization. Existing approved
issues do not need to be triaged again to use an implementation skill.

Keep one authoritative home for each rule: coding guidance in AGENTS.md, product vocabulary
in CONTEXT.md, setup/testing in their guides, lasting decisions in ADRs, and remaining work
in GitHub Issues. Update those sources when an agreed convention changes.
