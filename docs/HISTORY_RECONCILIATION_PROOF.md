# Reconciliation of protected branch history (design under #119)

**Status: draft and offline proof only.** This helper has no GitHub credentials,
does not produce a check, and cannot authorize a protected integration. It does
not change the refusal of an empty change inventory for normal deliveries.

## Exact transition

For a current canonical develop tip D and main tip M, a dedicated same-repository
PR into develop would propose a reconciliation commit H with ordered parents
[D, M]. Its tree is exactly D's complete tree. The GitHub merge preview P has
ordered parents [D, H] and the same tree as D and H. The installer must require
a conventional merge, then verify the actual merge has the preview tree and
parents, and that canonical M became an ancestor of the resulting develop tip.
A squash or rebase is not a substitute. A main promotion can itself produce a
new main-only commit by using a conventional merge, so a one-cycle smoke test is
not sufficient.

Use the real repository, PR number, branch and live refs, not a caller's
declaration. Fetch Git objects from the trusted repository; verify their
identities and full root trees. Re-read the refs, PR state, and preview before
publishing evidence or merging. Branch name is a scope guard, not authorization.
If PR, refs, evidence or availability changes, fail closed. The immutable proof
binds exact tips and object identities; it does not bless all historical commits
retroactively or substitute for review of pre-existing provenance.

## Still required before any integration

- A protected source of Git evidence with digest anchors accepted by a dedicated
  review contract. Retain required positive, negative and regression tests,
  authorization, and independent review. Do not teach a general delivery to
  accept missing files, and do not pretend candidate-supplied JSON is trusted.
- An installation path in which the already-protected verifier checks the
  installer as an ordinary substantive change. Prove trigger authority and
  availability on both protected refs before using the new route. The new code
  must not attest to its own installation. A candidate can never choose its
  trust root, write its own check, or suppress the normal required check.
- A disposable protected two-cycle rehearsal with exact App/check/read-back,
  wrong repository/ref/ancestor/tree/preview and staleness controls. The local
  tests only establish Git topology and rejection behavior.
- A separately authorized integration order after the above succeeds. Reanchor
  any promotion such as #297 to the new exact tuple and obtain its own official
  evidence. Do not weaken, suspend or replace the active rulesets as part of
  this draft. Do not infer G0 completion, approval of another PR, or authority
  to release.

An unrouted read adapter is provided for rehearsal. It reads only the fixed refs,
the explicitly selected PR and the four validated commit identifiers, with a
second live snapshot. The transport must be the existing protected authenticated
GET capability, never anything chosen by the PR. Its tests exercise exact read
sequence, malformed Git data, stale refs, and absent preview. This still does
not install the route or write any check.

The unrouted anchor prototype derives one virtual source
`git-proof/reconciliation-v1.json` from canonical reads. Its exact bytes and
digest must come from an official source artifact, not from an operator report.
Verification checks them against a fresh derivation before validating any line
range and digest. The existing delivery inventory is still untouched; wiring
a dedicated proof into the trusted collector and session contract is separate.

## Rehearsing the trigger on the installed branch

Do not assume that a pull-request event executes the new develop implementation.
For example, the trusted-source checkout in the #298 pull-request-target run
47704377911 was the older default main commit `8e89f647…`. The develop push run
47691181469 actually checked out its protected develop commit `48a83d1…`; its
separate failure over #293 was a stale base, not success for any new route.

The draft trigger helper checks the installed push's runtime/ref/checkout, the
authenticated Actions run ID and attempt, and the live develop tip. A rerun is
not automatically approved: it must be the exact installed push, with the new
attempt linked explicitly and all fresh live review evidence still valid.
The helper does not connect that path to a check or dispatch any run. This is
a narrower alternative to trusting an arbitrary PR event, to rehearse with
protected tooling and no status publication before adding any route.

The current neutral packet workflow has its own constraint: its collector
loads default-branch tooling (observed in run 47706404424) and the #298 draft
was not an eligible target. Do not infer the cause beyond the observed guard,
and do not substitute a locally generated packet as an official artifact.
The unrouted lane helper assembles one advisory source from an authenticated
protected push and verified live Git graph, and checks that the two agree on
the installed base. It has no ability to publish checks or lift a rule.

Both existing gates deliberately reject an empty material diff: the ordinary
session collector requires changed files, and the ordinary issue handoff
preparation also rejects an empty material diff. Keep both guards in place.
The draft requirements adapter reuses the existing session matrix verifier,
but supplies only the dedicated authenticated virtual Git source and an
exact-target, App-bound inventory of passed controls. This is not yet an
official collector. The next integration must produce this separate technical
artifact from an installed workflow, then authenticate it and retain all
session/authorization/revocation rules in the protected evaluator.

For rehearsal, `python -m scripts.history_reconciliation_packet <PR>` is a
read-only entry point for the installed runner. It reads the GitHub event and
checkout identity, allows only literal GitHub GETs needed for one packet, and
emits advisory source bytes, not a verdict. Its output alone is never an
official artifact. No workflow invokes it in this draft. It fails closed
outside a protected-push context; never run it from a candidate checkout.
