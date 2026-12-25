#!/usr/bin/env bash
# Verdict for the required queue check `stage-b-verdict` (ADR-SYS-003 D3).
# Pure function of its environment so the gate can test every branch without
# GitHub. (The campaign freeze, D7, is NOT judged here: this script runs from
# the candidate's checkout and could be edited by it; the freeze is enforced
# by .github/workflows/freeze-guard.yml, required via the ruleset and run from
# main, with scripts/freeze_guard.sh from the base.)
#
#   RESULT     needs.stage-b-slices.result      success | skipped | failure | cancelled
#   DOCS_ONLY  needs.release-class.outputs.docs_only   true | false | ''
#   EVENT      github.event_name                 pull_request | merge_group | push | workflow_dispatch
#   DRAFT      github.event.pull_request.draft   true | false | ''
#   CHAIN_REUSED       needs.stage-b-slices.outputs.chain_reused       true | false | ''
#   CHAIN_VERDICT_RUN  needs.stage-b-slices.outputs.chain_verdict_run  the minting run, when reused
#
# Exit 0 = the candidate may land as far as Stage B is concerned.
# Exit 1 = it may not. Every message says why.
set -euo pipefail
RESULT="${RESULT:-}"; DOCS_ONLY="${DOCS_ONLY:-}"; EVENT="${EVENT:-}"; DRAFT="${DRAFT:-}"
CHAIN_REUSED="${CHAIN_REUSED:-}"; CHAIN_VERDICT_RUN="${CHAIN_VERDICT_RUN:-}"
echo "stage-b-slices result: '${RESULT}'; docs_only: '${DOCS_ONLY}'; event: '${EVENT}'; draft: '${DRAFT}'; chain reused: '${CHAIN_REUSED}'"

case "$RESULT" in
  success)
    # ADR-SYS-005 step 3: the prefix ran on this head; for the chain, a verdict
    # that main minted for the same chain inputs was verified and stood in.
    if [ "$CHAIN_REUSED" = "true" ]; then
      if [ "$EVENT" = "workflow_dispatch" ]; then
        echo "a dispatched run must run the chain in full, but a verdict was reused" >&2; exit 1
      fi
      case "$CHAIN_VERDICT_RUN" in
        ''|*[!0-9]*) echo "the chain was reported as reused, but no minting run is named" >&2; exit 1 ;;
      esac
      echo "Stage B prefix passed on this exact head; the chain verdict of main run ${CHAIN_VERDICT_RUN} was verified for the same chain inputs"
      # A notice annotation on this check run, so a reader of the checks (the
      # landing tool, ADR-SYS-006) can tell a reused verdict from a skipped chain.
      echo "::notice title=stage-b-chain-verdict-reused::main run ${CHAIN_VERDICT_RUN}"
    else
      echo "Stage B passed on this exact head"
    fi ;;
  skipped)
    if [ "$DOCS_ONLY" = "true" ]; then
      echo "documentation-only candidate: Stage B is not required (ADR-SYS-002 D1)"
    elif [ "$EVENT" = "pull_request" ] && [ "$DRAFT" = "true" ]; then
      echo "draft pull request: Stage B is deferred to ready_for_review (#2413)"
    else
      echo "Stage B was skipped without an allowed reason" >&2; exit 1
    fi ;;
  *) echo "Stage B did not pass (result: '${RESULT}')" >&2; exit 1 ;;
esac
