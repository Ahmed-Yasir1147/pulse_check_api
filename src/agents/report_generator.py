"""Build a Markdown report from the API plan and recorded test results."""

import json
from collections import defaultdict
from typing import Any

from pydantic import ValidationError

from src.schemas.schemas import ApiPlan, RequestSpec, TestCaseResult
from src.schemas.state import AgentState


_SENSITIVE_HEADERS = {"authorization", "cookie", "set-cookie", "x-api-key"}


def _json_block(value: Any) -> str:
    # converts JSON into md
    rendered = json.dumps(value, indent=2, ensure_ascii=False, default=str)
    fence = "````" if "```" in rendered else "```"
    return f"{fence}json\n{rendered}\n{fence}"


def _request_details(request: RequestSpec) -> dict[str, Any]:
    headers = {
        name: "[REDACTED]" if name.lower() in _SENSITIVE_HEADERS else value
        for name, value in request.headers.items()
    }
    return {
        "path_params": request.path_params,
        "query_params": request.query_params,
        "headers": headers,
        "body": request.body,
    }


def _expected_status(test_case: Any) -> str:
    expected = test_case.expected_response.status
    parts = [str(code) for code in expected.codes]
    parts.extend(f"{item.minimum}-{item.maximum}" for item in expected.ranges)
    return ", ".join(parts)


def _case_status(result: TestCaseResult | None) -> str:
    if result is None:
        return "Not run"
    return result.outcome.capitalize()


def generate_report(state: AgentState) -> str:
    """Format a validated plan and its available results as Markdown."""
    raw_plan = state.get("plan")
    if not raw_plan:
        return "# API Test Report\n\nNo API plan is available."

    try:
        plan = ApiPlan.model_validate(raw_plan)
        results = [
            TestCaseResult.model_validate(item)
            for item in state.get("test_case_results", [])
        ]
    except ValidationError as error:
        return f"# API Test Report\n\nReport data is invalid: {error}"

    result_by_case = {
        (result.endpoint_id, result.test_case_id): result for result in results
    }
    test_cases = [
        (endpoint, case)
        for endpoint in plan.endpoints
        for case in endpoint.test_cases
    ]
    counts = defaultdict(int)
    for endpoint, case in test_cases:
        result = result_by_case.get((endpoint.endpoint_id, case.test_case_id))
        counts[result.outcome if result else "not_run"] += 1

    lines = [
        "# API Test Report",
        "",
        "## Overview",
        "",
        f"- **Base URL:** `{plan.base_url}`",
        f"- **API purpose:** {plan.api_purpose}",
        f"- **Endpoints:** {len(plan.endpoints)}",
        f"- **Test cases:** {len(test_cases)}",
        f"- **Passed:** {counts['passed']}",
        f"- **Failed:** {counts['failed']}",
        f"- **Not run:** {counts['not_run']}",
        f"- **Attempts:** {sum(len(result.attempts) for result in results)}",
        f"- **Execution:** {'Complete' if counts['not_run'] == 0 else 'Incomplete'}",
    ]

    if plan.assumptions:
        lines.extend(["", "### Plan assumptions", ""])
        lines.extend(f"- {assumption}" for assumption in plan.assumptions)

    if state.get("validation_issues"):
        lines.extend(["", "### Intake notes", ""])
        for issue in state["validation_issues"]:
            if isinstance(issue, dict):
                lines.append(f"- **{issue.get('field', 'Input')}:** {issue.get('message', issue)}")
            else:
                lines.append(f"- {issue}")

    lines.extend(["", "## Endpoint details"])
    for endpoint in plan.endpoints:
        lines.extend([
            "",
            f"### {endpoint.method} `{endpoint.path}` - {endpoint.name or endpoint.endpoint_id}",
        ])
        if endpoint.description:
            lines.extend(["", endpoint.description])
        if endpoint.auth_required is not None:
            auth = "required" if endpoint.auth_required else "not required"
            if endpoint.auth_method:
                auth += f" ({endpoint.auth_method})"
            lines.extend(["", f"**Authentication:** {auth}"])

        for case in endpoint.test_cases:
            result = result_by_case.get((endpoint.endpoint_id, case.test_case_id))
            lines.extend([
                "",
                f"#### {case.test_case_id} - {_case_status(result)}",
                "",
                f"**Purpose:** {case.purpose}",
                f"**Expected status:** {_expected_status(case)}",
                f"**Replay policy:** {case.replay_constraints.replay_policy} - {case.replay_constraints.reason}",
                "",
                "**Planned request input:**",
                _json_block(_request_details(case.request)),
            ])
            if case.expected_response.body_expectations:
                lines.append(
                    "**Expected body:** "
                    + "; ".join(case.expected_response.body_expectations)
                )
            if case.expected_response.notes:
                lines.append(f"**Expected response notes:** {case.expected_response.notes}")
            if case.assumptions:
                lines.append("**Assumptions:** " + "; ".join(case.assumptions))

            if not result:
                lines.extend(["", "No execution result was recorded."])
                continue

            lines.extend(["", f"**Interpretation:** {result.interpretation}"])
            for attempt in result.attempts:
                lines.extend([
                    "",
                    f"##### Attempt {attempt.attempt_number}",
                    "",
                    "**Request input:**",
                    _json_block(_request_details(attempt.request)),
                    "",
                    "**Response output:**",
                    _json_block(attempt.response.model_dump(mode="json")),
                    "",
                    f"**Expected status matched:** {'Yes' if attempt.status_matched else 'No'}",
                ])
                if attempt.evaluator_decision:
                    lines.append(f"**Evaluator decision:** {attempt.evaluator_decision}")
                if attempt.evaluator_reason:
                    lines.append(f"**Evaluator reason:** {attempt.evaluator_reason}")
                if attempt.evaluator_request:
                    lines.extend([
                        "**Evaluator-proposed request:**",
                        _json_block(_request_details(attempt.evaluator_request)),
                    ])

    return "\n".join(lines).rstrip() + "\n"


def report_generator_node(state: AgentState) -> dict[str, str]:
    """LangGraph node that stores the Markdown report in the parent state."""
    return {"report_markdown": generate_report(state)}
