"""State contracts for the main graph and the Executor subgraph."""

from operator import add
from typing import Annotated, Any, Literal, TypedDict


class AgentState(TypedDict, total=False):
    raw_input: str | dict[str, Any] | list[Any]
    input_format: Literal["text", "json", "openapi"]
    user_answers: list[str]
    intake_draft: dict[str, Any] | None
    validation_issues: list[dict[str, Any] | str]
    clarification_questions: list[str]
    optional_clarification_offered: bool
    planner_status: Literal["needs_clarification", "plan_ready", "unsupported_input", "planning_error"]
    planner_error: str | None
    workflow_error: str | None
    plan: dict[str, Any] | None
    test_case_results: Annotated[list[dict[str, Any]], add]
    report_markdown: str


class ExecutorState(TypedDict, total=False):
    """Executor/Evaluator subgraph state; cursor and retry fields stay private to it."""
    # These keys form the subgraph's interface with AgentState.
    plan: dict[str, Any] | None
    test_case_results: Annotated[list[dict[str, Any]], add]
    workflow_error: str | None
    # These keys are internal to the Executor/Evaluator subgraph.
    executor_status: Literal[
        "case_passed", "needs_evaluation", "case_failed", "complete", "execution_error"
    ]
    executor_error: str | None
    current_test_case_index: int
    current_attempts: list[dict[str, Any]]
    evaluator_decision: Literal["retry", "stop"] | None
    evaluator_request: dict[str, Any] | None
    evaluator_reason: str | None
