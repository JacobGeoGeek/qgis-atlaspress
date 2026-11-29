# Issue Tracker: GitHub

Backend work lives in `JacobGeoGeek/atlaspress`. Plugin work lives in
`JacobGeoGeek/qgis-atlaspress`. Keep each change with the repository that owns it;
link coordinated work using full references such as `JacobGeoGeek/qgis-atlaspress#24`.

Use the GitHub CLI or an available GitHub connector. Always specify the repository when
working across both clones. A sibling directory is convenient locally, not a project requirement.

## Reading and Planning

```sh
gh issue view 24 --repo JacobGeoGeek/qgis-atlaspress --comments
gh issue list --repo JacobGeoGeek/qgis-atlaspress --state open
```

Read the issue body, comments, linked parent, and relevant decisions before implementation.
If GitHub is unavailable, use a supplied issue snapshot and clearly report what could not
be verified. Do not invent requirements or silently create a second local issue tracker.

A ready issue describes the expected behavior, acceptance checks, dependencies, and safety
limits. Split large work into issues that can be tested independently. Use native sub-issues
and blocking links when available; otherwise record full `Part of:` and `Blocked by:` links
in the issue body. Do not proceed past an unresolved blocking dependency.

## Writes and Completion

Creating, commenting, assigning, labeling, editing, and closing issues are GitHub writes.
Obtain the user's approval for the intended operation. A skill saying "publish" means
propose a GitHub issue here, then publish only with approval. A skill saying "fetch the
ticket" means read the issue and its comments.

When authorized, use commands such as `gh issue create --repo JacobGeoGeek/qgis-atlaspress`
or the connector equivalent. Report changes and verification before proposing completion.
Commits, pushes, PR creation, and merging each remain subject to the approval rule in AGENTS.md.

**PRs as a request surface: no.** Review PRs as changes, not automatically as incoming
feature requests in the triage queue. Use [triage-labels.md](triage-labels.md) for issue roles.
