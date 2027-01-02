from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import asdict, dataclass
from typing import Any, TYPE_CHECKING

from .core import (
    AgentRun,
    AgentRunStore,
    AgentStep,
    EgressClass,
    RiskClass,
    Sensitivity,
)
from .plan_store import PlanStore, PlanStoreError
from .replan_planner import ReadReplanProposal, ReplanPlannerError, TypedReadReplanPlanner
from .replan_runtime import PersistentReadReplanner, ReplanJournalError, plan_digest
from .replanner import ReplanError

if TYPE_CHECKING:
    from .review_orchestrator import ReadReviewStore


class ReplanPreviewError(RuntimeError):
    pass


def _payload_sha256(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _split_bound_preview_id(preview_id: str) -> tuple[str, str]:
    if not isinstance(preview_id, str):
        raise ReplanPreviewError("replan preview id has invalid payload binding")
    internal_id, separator, expected_digest = preview_id.rpartition(".")
    if (
        separator != "."
        or not internal_id
        or len(expected_digest) != 64
        or any(character not in "0123456789abcdef" for character in expected_digest)
    ):
        raise ReplanPreviewError("replan preview id has invalid payload binding")
    return internal_id, expected_digest


@dataclass(frozen=True)
class StoredReplanPreview:
    run_id: str
    before_digest: str
    revision: int
    replan_count: int
    rationale: str
    prompt_sha256: str
    model: str | None
    window_start: int
    window_end: int
    removable_step_ids: tuple[str, ...]
    immutable_prefix_ids: tuple[str, ...]
    immutable_tail_ids: tuple[str, ...]
    steps: tuple[dict[str, Any], ...]

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @staticmethod
    def from_json(raw: str) -> "StoredReplanPreview":
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ReplanPreviewError("stored replan preview is invalid JSON") from exc
        if not isinstance(payload, dict):
            raise ReplanPreviewError("stored replan preview is not an object")
        expected = {
            "run_id",
            "before_digest",
            "revision",
            "replan_count",
            "rationale",
            "prompt_sha256",
            "model",
            "window_start",
            "window_end",
            "removable_step_ids",
            "immutable_prefix_ids",
            "immutable_tail_ids",
            "steps",
        }
        if set(payload) != expected:
            raise ReplanPreviewError("stored replan preview has an unsupported schema")
        try:
            steps = tuple(payload["steps"])
            if not all(isinstance(item, dict) for item in steps):
                raise TypeError("steps")
            return StoredReplanPreview(
                run_id=str(payload["run_id"]),
                before_digest=str(payload["before_digest"]),
                revision=int(payload["revision"]),
                replan_count=int(payload["replan_count"]),
                rationale=str(payload["rationale"]),
                prompt_sha256=str(payload["prompt_sha256"]),
                model=None if payload["model"] is None else str(payload["model"]),
                window_start=int(payload["window_start"]),
                window_end=int(payload["window_end"]),
                removable_step_ids=tuple(str(value) for value in payload["removable_step_ids"]),
                immutable_prefix_ids=tuple(str(value) for value in payload["immutable_prefix_ids"]),
                immutable_tail_ids=tuple(str(value) for value in payload["immutable_tail_ids"]),
                steps=steps,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ReplanPreviewError("stored replan preview has invalid field types") from exc


def _step_payload(step: AgentStep) -> dict[str, Any]:
    return {
        "id": step.id,
        "tool": step.tool,
        "args": step.args,
        "risk": step.risk.value,
        "sensitivity": step.sensitivity.value,
        "egress": step.egress.value,
        "origin": step.origin,
        "idempotent": step.idempotent,
        "conversation_id": step.conversation_id,
        "summary": step.summary,
    }


def _step_from_payload(payload: dict[str, Any]) -> AgentStep:
    expected = {
        "id",
        "tool",
        "args",
        "risk",
        "sensitivity",
        "egress",
        "origin",
        "idempotent",
        "conversation_id",
        "summary",
    }
    if set(payload) != expected or not isinstance(payload.get("args"), dict):
        raise ReplanPreviewError("stored replacement step has an unsupported schema")
    if type(payload.get("idempotent")) is not bool:
        raise ReplanPreviewError("stored replacement step has invalid field types")
    try:
        return AgentStep(
            id=str(payload["id"]),
            tool=str(payload["tool"]),
            args=dict(payload["args"]),
            risk=RiskClass(payload["risk"]),
            sensitivity=Sensitivity(payload["sensitivity"]),
            egress=EgressClass(payload["egress"]),
            origin=str(payload["origin"]),
            idempotent=payload["idempotent"],
            conversation_id=(
                None
                if payload["conversation_id"] is None
                else str(payload["conversation_id"])
            ),
            summary=str(payload["summary"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ReplanPreviewError("stored replacement step has invalid field types") from exc


class ReplanPreviewService:
    """Create and atomically consume reviewed LLM read-replan previews."""

    def __init__(
        self,
        run_store: AgentRunStore,
        replanner: PersistentReadReplanner,
        planner: TypedReadReplanPlanner,
        preview_store: PlanStore,
        review_store: "ReadReviewStore | None" = None,
    ):
        self.run_store = run_store
        self.replanner = replanner
        self.planner = planner
        self.preview_store = preview_store
        self.review_store = review_store

    def _recover_or_raise(self, run_id: str) -> None:
        self.replanner.recover(run_id)
        if self.replanner.journal.conflicts(run_id):
            raise ReplanPreviewError("run has an unresolved replan recovery conflict")

    async def preview(
        self,
        run_id: str,
        *,
        model: str | None = None,
    ) -> tuple[str, int, StoredReplanPreview, ReadReplanProposal]:
        try:
            self._recover_or_raise(run_id)
            run = self.run_store.load(run_id)
            if run is None:
                raise KeyError(run_id)
            revision, replan_count = self.replanner.journal.revision_state(run_id)
            before_digest = plan_digest(run)
            proposal = await self.planner.preview(
                run,
                replan_count=replan_count,
                model=model,
            )
        except KeyError:
            raise
        except (ReplanPlannerError, ReplanError, ReplanJournalError) as exc:
            raise ReplanPreviewError(str(exc)) from exc

        stored = StoredReplanPreview(
            run_id=run_id,
            before_digest=before_digest,
            revision=revision,
            replan_count=replan_count,
            rationale=proposal.rationale,
            prompt_sha256=proposal.prompt_sha256,
            model=model,
            window_start=proposal.window.start,
            window_end=proposal.window.end,
            removable_step_ids=proposal.window.removable_step_ids,
            immutable_prefix_ids=proposal.window.immutable_prefix_ids,
            immutable_tail_ids=proposal.window.immutable_tail_ids,
            steps=tuple(_step_payload(step) for step in proposal.steps),
        )
        stored_payload = stored.to_json()
        internal_id, ttl = self.preview_store.save(stored_payload)
        preview_id = f"{internal_id}.{_payload_sha256(stored_payload)}"
        return preview_id, ttl, stored, proposal

    def run_of(self, preview_id: str) -> str | None:
        """The run that a preview would change, without using the preview up. None if there is no such preview."""
        stored = self.preview_store.peek(_split_bound_preview_id(preview_id)[0])
        return None if stored is None else StoredReplanPreview.from_json(stored).run_id

    def apply(self, preview_id: str) -> tuple[AgentRun, dict[str, Any], StoredReplanPreview]:
        # The public token binds the exact stored bytes reviewed by the client.
        # Consume the internal row first so a mismatch is still a terminal,
        # single-use refusal rather than a retryable way to probe store state.
        internal_id, expected_digest = _split_bound_preview_id(preview_id)
        try:
            stored_payload = self.preview_store.consume(internal_id)
        except PlanStoreError as exc:
            raise ReplanPreviewError(str(exc)) from exc
        actual_digest = _payload_sha256(stored_payload)
        if not hmac.compare_digest(actual_digest, expected_digest):
            raise ReplanPreviewError("stored replan preview payload integrity mismatch")
        stored = StoredReplanPreview.from_json(stored_payload)

        try:
            self._recover_or_raise(stored.run_id)
            run = self.run_store.load(stored.run_id)
            if run is None:
                raise KeyError(stored.run_id)
            revision, replan_count = self.replanner.journal.revision_state(stored.run_id)
            if plan_digest(run) != stored.before_digest:
                raise ReplanPreviewError("replan preview is stale because the run changed")
            if revision != stored.revision or replan_count != stored.replan_count:
                raise ReplanPreviewError("replan preview is stale because revision state changed")

            window = self.replanner.policy.window(run)
            if (
                window.start != stored.window_start
                or window.end != stored.window_end
                or window.removable_step_ids != stored.removable_step_ids
                or window.immutable_prefix_ids != stored.immutable_prefix_ids
                or window.immutable_tail_ids != stored.immutable_tail_ids
            ):
                raise ReplanPreviewError("replan preview window no longer matches the run")

            steps = [_step_from_payload(payload) for payload in stored.steps]
            revised, receipt = self.replanner.apply(
                stored.run_id,
                steps,
                reason=stored.rationale,
            )
        except KeyError:
            raise
        except (ReplanError, ReplanJournalError) as exc:
            raise ReplanPreviewError(str(exc)) from exc

        if (
            receipt.from_revision != stored.revision
            or receipt.removed_step_ids != stored.removable_step_ids
            or receipt.immutable_prefix_ids != stored.immutable_prefix_ids
            or receipt.immutable_tail_ids != stored.immutable_tail_ids
        ):
            # The authoritative replan has already been persisted. Marking this as
            # an error is safer than pretending the preview receipt matched; the
            # journal remains the source of truth for operator review.
            raise ReplanPreviewError("committed replan receipt does not match reviewed preview")

        if self.review_store is not None:
            review = self.review_store.get(revised.id)
            if review["enabled"] and review["waiting"]:
                completed_step_id = review.get("completed_step_id")
                completed_tool = review.get("completed_tool")
                if not isinstance(completed_step_id, str) or not isinstance(completed_tool, str):
                    raise ReplanPreviewError(
                        "committed replan cannot rebind an incomplete read review checkpoint"
                    )
                self.review_store.set_waiting(
                    revised.id,
                    completed_step_id=completed_step_id,
                    completed_tool=completed_tool,
                    window_start=receipt.start,
                    window_end=receipt.new_end,
                    removable_step_ids=list(receipt.added_step_ids),
                )

        # Keep the service contract identical to the eventual HTTP shape: tuples
        # become JSON arrays and no Python-specific container leaks to callers.
        receipt_payload = json.loads(json.dumps(receipt.to_dict(), ensure_ascii=False))
        return revised, receipt_payload, stored
