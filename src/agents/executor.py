"""Execute one planned test case per node call."""

from typing import Any

from pydantic import ValidationError

from src.config import CONFIG
from src.schemas.schemas import (
    ApiPlan,
    RequestSpec,
    TestAttemptResult,
    TestCasePlan,
    TestCaseResult,
)
from src.schemas.state import ExecutorState
from src.utils.helper import hit_api
from src.utils.validator import response_status_matches

MAX_ATTEMPTS = CONFIG["execution"]["max_attempts_per_test"]

def _idempotency_header(request: RequestSpec) -> tuple[str, str] | None:
    return next(
        (
            (name.lower(), value)
            for name, value in request.headers.items()
            if "idempotency" in name.lower() and value
        ),
        None,
    )


def _can_retry(test_case: TestCasePlan, request: RequestSpec) -> bool:
    policy = test_case.replay_constraints.replay_policy
    if policy == "safe":
        return True
    retry_key = _idempotency_header(request)
    return policy == "idempotency_key_required" and retry_key is not None and (
        retry_key == _idempotency_header(test_case.request)
    )


def _finish_case(
    *,
    endpoint_id: str,
    test_case: TestCasePlan,
    attempts: list[TestAttemptResult],
    index: int,
    total_cases: int,
    outcome: str,
    interpretation: str,
) -> dict[str, Any]:
    result = TestCaseResult(
        endpoint_id=endpoint_id,
        test_case_id=test_case.test_case_id,
        outcome=outcome,
        attempts=attempts,
        interpretation=interpretation,
    )
    return {
        "executor_status": (
            "complete" if index + 1 == total_cases
            else "case_passed" if outcome == "passed"
            else "case_failed"
        ),
        "executor_error": None,
        "current_test_case_index": index + 1,
        "current_attempts": [],
        "test_case_results": [result.model_dump(mode="json")],
        "evaluator_decision": None,
        "evaluator_request": None,
        "evaluator_reason": None,
    }


def _error(message: str) -> dict[str, Any]:
    return {"executor_status": "execution_error", "executor_error": message}


async def executor_node(state: ExecutorState) -> dict[str, Any]:
    """Execute the current case, or resume it with the Evaluator's retry decision."""
    if not state.get("plan"):
        return _error("No validated API plan is available.")

    try:
        plan = ApiPlan.model_validate(state["plan"])
        attempts = [
            TestAttemptResult.model_validate(item)
            for item in state.get("current_attempts", [])
        ]
    except ValidationError as error:
        return _error(f"Invalid plan or attempt state: {error}")

    cases = [
        (endpoint, test_case)
        for endpoint in plan.endpoints
        for test_case in endpoint.test_cases
    ]
    index = state.get("current_test_case_index", 0)
    if index < 0:
        return _error("Current test case index cannot be negative.")
    if index >= len(cases):
        return {"executor_status": "complete", "executor_error": None}

    endpoint, test_case = cases[index]
    decision = state.get("evaluator_decision")
    evaluator_reason = state.get("evaluator_reason") or ""
    if decision not in (None, "retry", "stop"):
        return _error("Evaluator decision must be 'retry' or 'stop'.")

    if decision == "stop":
        if not attempts:
            return _error("Evaluator cannot stop a test case before an attempt is recorded.")
        attempts[-1] = attempts[-1].model_copy(update={
            "evaluator_decision": "stop",
            "evaluator_reason": evaluator_reason,
            "evaluator_request": None,
        })
        return _finish_case(
            endpoint_id=endpoint.endpoint_id,
            test_case=test_case,
            attempts=attempts,
            index=index,
            total_cases=len(cases),
            outcome="failed",
            interpretation=evaluator_reason or "The Evaluator did not approve a retry.",
        )

    if decision == "retry":
        if not attempts:
            return _error("Evaluator cannot retry a test case before an attempt is recorded.")
        if len(attempts) >= MAX_ATTEMPTS:
            return _finish_case(
                endpoint_id=endpoint.endpoint_id,
                test_case=test_case,
                attempts=attempts,
                index=index,
                total_cases=len(cases),
                outcome="failed",
                interpretation=f"The {MAX_ATTEMPTS}-attempt limit has been reached.",
            )
        try:
            request = RequestSpec.model_validate(state.get("evaluator_request"))
        except ValidationError as error:
            return _error(f"Evaluator retry request is invalid: {error}")
        attempts[-1] = attempts[-1].model_copy(update={
            "evaluator_decision": "retry",
            "evaluator_reason": evaluator_reason,
            "evaluator_request": request,
        })
        if not _can_retry(test_case, request):
            return _finish_case(
                endpoint_id=endpoint.endpoint_id,
                test_case=test_case,
                attempts=attempts,
                index=index,
                total_cases=len(cases),
                outcome="failed",
                interpretation=(
                    evaluator_reason
                    + " Retry was blocked by the test case's replay policy."
                ).strip(),
            )
    elif attempts:
        return {"executor_status": "needs_evaluation", "executor_error": None}
    else:
        request = test_case.request

    response = await hit_api(plan, endpoint, request)
    status_matched = response_status_matches(
            response.status_code, test_case.expected_response.status
        )

    attempts.append(TestAttemptResult(
        attempt_number=len(attempts) + 1,
        request=request,
        response=response,
        status_matched=status_matched,
    ))

    if status_matched:
        interpretation = (
            f"HTTP {response.status_code} matched the expected status. "
            "Response body expectations were not checked."
        )
        return _finish_case(
            endpoint_id=endpoint.endpoint_id,
            test_case=test_case,
            attempts=attempts,
            index=index,
            total_cases=len(cases),
            outcome="passed",
            interpretation=interpretation,
        )

    if len(attempts) >= MAX_ATTEMPTS:
        return _finish_case(
            endpoint_id=endpoint.endpoint_id,
            test_case=test_case,
            attempts=attempts,
            index=index,
            total_cases=len(cases),
            outcome="failed",
            interpretation=f"The expected status was not received within {MAX_ATTEMPTS} attempts.",
        )

    return {
        "executor_status": "needs_evaluation",
        "executor_error": None,
        "current_attempts": [item.model_dump(mode="json") for item in attempts],
        "evaluator_decision": None,
        "evaluator_request": None,
        "evaluator_reason": None,
    }
