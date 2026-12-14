"""Deterministic checks for API intake, plans, and response statuses."""

import re
from urllib.parse import urlsplit

from src.schemas.schemas import (
    ApiIntakeDraft,
    ApiPlan,
    EndpointIntake,
    EvaluatorDecision,
    ExpectedStatus,
    RequestSpec,
    StatusRange,
    ValidationIssue,
)


METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
BODY_METHODS = {"POST", "PUT", "PATCH"}
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
HEALTH_CHECK_PATTERN = re.compile(
    r"\bhealth[\s_-]*(?:check|endpoint)\b|/(?:health|healthz|ready|readyz|live|livez)\b|"
    r"\b(?:readiness|liveness)(?:[\s_-]*(?:check|probe|endpoint))?\b",
    re.IGNORECASE,
)


def validate_base_url(value: str) -> str:
    """Check an HTTP(S) base URL's syntax and remove its trailing slash."""
    value = value.strip()
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError as error:
        raise ValueError("invalid base URL") from error
    if (
        not value
        or any(char.isspace() for char in value)
        or parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.netloc.endswith(":")
    ):
        raise ValueError("base URL must be a valid HTTP(S) URL without credentials or query")
    return value.rstrip("/")


def response_status_matches(status_code: int | None, expected: ExpectedStatus) -> bool:
    """Return whether an HTTP status matches an expected code or inclusive range."""
    if status_code is None:
        return False
    return status_code in expected.codes or any(
        item.minimum <= status_code <= item.maximum for item in expected.ranges
    )


def validate_evaluator_decision(
    decision: EvaluatorDecision, previous_request: RequestSpec
) -> str | None:
    """Reject a retry that would repeat the exact same request."""
    if decision.decision == "retry" and decision.revised_request == previous_request:
        return "The proposed retry does not change the request input."
    return None


def is_runnable_endpoint(endpoint: EndpointIntake) -> bool:
    """An endpoint needs a method, route, and values for any path placeholders."""
    method = (endpoint.method or "").strip().upper()
    path = (endpoint.path or "").strip()
    try:
        parsed = urlsplit(path)
    except ValueError:
        return False
    if (
        method not in METHODS
        or not path.startswith("/")
        or parsed.scheme
        or parsed.netloc
        or "?" in path
        or "#" in path
    ):
        return False
    names = set(re.findall(r"\{([^{}]+)\}", path))
    return names <= endpoint.path_parameter_values.keys()


def normalize_intake_draft(draft: ApiIntakeDraft) -> ApiIntakeDraft:
    """Trim fields, uppercase methods, and fill in missing endpoint IDs."""
    endpoints = []
    used_ids: set[str] = set()
    for index, endpoint in enumerate(draft.endpoints, 1):
        endpoint_id = endpoint.endpoint_id or f"endpoint_{index}"
        if endpoint_id in used_ids:
            endpoint_id = f"endpoint_{index}"
        while endpoint_id in used_ids:
            endpoint_id += "_2"
        used_ids.add(endpoint_id)
        endpoints.append(endpoint.model_copy(update={
            "endpoint_id": endpoint_id,
            "method": endpoint.method.strip().upper() if endpoint.method else None,
            "path": endpoint.path.strip() if endpoint.path else None,
        }))
    base_url = validate_base_url(draft.base_url) if draft.base_url else None
    return draft.model_copy(update={"base_url": base_url, "endpoints": endpoints})


def apply_health_check_defaults(
    draft: ApiIntakeDraft, input_text: str
) -> ApiIntakeDraft:
    """Convert same-base health URLs to routes and default omitted routes to ``/``."""
    health_indices = [
        index for index, endpoint in enumerate(draft.endpoints)
        if HEALTH_CHECK_PATTERN.search(" ".join(filter(None, (
            endpoint.endpoint_id, endpoint.name, endpoint.description, endpoint.path,
        ))))
    ]
    requested = bool(HEALTH_CHECK_PATTERN.search(input_text))
    if not requested and not health_indices:
        return draft

    endpoints = list(draft.endpoints)
    if not health_indices:
        if len(endpoints) == 1 and not is_runnable_endpoint(endpoints[0]):
            health_indices = [0]
        else:
            return draft

    index = health_indices[0]
    endpoint = endpoints[index]
    updates = {"name": endpoint.name or "Health Check"}
    path = (endpoint.path or "").strip()
    if path:
        try:
            parsed_path = urlsplit(path)
            parsed_base = urlsplit(draft.base_url or "")
        except ValueError:
            parsed_path = parsed_base = None
        if (
            parsed_path
            and parsed_base
            and parsed_path.scheme.lower() in {"http", "https"}
            and parsed_path.scheme.lower() == parsed_base.scheme.lower()
            and parsed_path.netloc.lower() == parsed_base.netloc.lower()
            and not parsed_path.query
            and not parsed_path.fragment
        ):
            path = parsed_path.path or "/"
            base_path = parsed_base.path.rstrip("/")
            if base_path and (path == base_path or path.startswith(base_path + "/")):
                path = path[len(base_path):] or "/"
            updates["path"] = path
    if not path:
        path = "/"
        updates["path"] = path
    if not (endpoint.method or "").strip():
        updates["method"] = "GET"
    if endpoint.request_body_schema is None and endpoint.request_body_example is None:
        updates["request_body_required"] = False
    if not endpoint.expected_status_codes and not endpoint.expected_status_ranges:
        updates["expected_status_ranges"] = [StatusRange(minimum=200, maximum=299)]
    endpoints[index] = endpoint.model_copy(update=updates)
    return draft.model_copy(update={"endpoints": endpoints})


def validate_intake_draft(draft: ApiIntakeDraft) -> list[ValidationIssue]:
    """Mark only URL and absence of a runnable endpoint as blocking."""
    issues: list[ValidationIssue] = []
    if not draft.base_url:
        issues.append(ValidationIssue(
            field="base_url", message="Base URL is missing.",
            question="What is the API base URL, including http:// or https://?", blocking=True,
        ))
    else:
        try:
            validate_base_url(draft.base_url)
        except ValueError:
            issues.append(ValidationIssue(
                field="base_url", message="Base URL is invalid.",
                question="Please provide a valid HTTP or HTTPS base URL.", blocking=True,
            ))

    if not any(is_runnable_endpoint(endpoint) for endpoint in draft.endpoints):
        issues.append(ValidationIssue(
            field="endpoints",
            message="At least one endpoint needs a supported method, route, and path values.",
            question=(
                "Please provide at least one executable endpoint: method, path, and sample values "
                "for any path parameters."
            ),
            blocking=True,
        ))

    for index, endpoint in enumerate(draft.endpoints):
        label = endpoint.name or f"endpoint {index + 1}"
        if not is_runnable_endpoint(endpoint):
            missing = []
            if (endpoint.method or "").strip().upper() not in METHODS:
                missing.append("a supported HTTP method")
            path = (endpoint.path or "").strip()
            try:
                parsed = urlsplit(path)
            except ValueError:
                parsed = None
            if (
                not path.startswith("/") or parsed is None or parsed.scheme or parsed.netloc
                or "?" in path or "#" in path
            ):
                missing.append("a route path beginning with /")
            names = set(re.findall(r"\{([^{}]+)\}", path))
            missing_values = names - endpoint.path_parameter_values.keys()
            if missing_values:
                missing.append("sample values for " + ", ".join(sorted(missing_values)))
            issues.append(ValidationIssue(
                field=f"endpoints[{index}]",
                message=f"{label} is not included in the executable plan.",
                question=f"To test {label}, provide {' and '.join(missing)}.",
            ))
            continue

        method = (endpoint.method or "").strip().upper()
        if (
            method in BODY_METHODS
            and endpoint.request_body_required is not False
            and endpoint.request_body_schema is None
            and endpoint.request_body_example is None
        ):
            issues.append(ValidationIssue(
                field=f"endpoints[{index}].request_body_example",
                message=f"Request body details are missing for {label}; the plan may use an empty body.",
                question=f"Does {label} need a request body? If so, provide an example or schema.",
            ))
        if endpoint.auth_required and not endpoint.auth_method:
            issues.append(ValidationIssue(
                field=f"endpoints[{index}].auth_method",
                message=f"The authentication method is unknown for {label}.",
                question=f"What authentication method does {label} use? Do not send a secret.",
            ))
    return issues


def validate_api_plan(plan: ApiPlan, intake: ApiIntakeDraft) -> list[str]:
    """Check that planned requests preserve intake details and retry safety."""
    issues: list[str] = []
    try:
        if validate_base_url(plan.base_url) != validate_base_url(intake.base_url or ""):
            issues.append("The plan changed the supplied base URL.")
    except ValueError:
        issues.append("The plan has an invalid base URL.")

    if len(plan.endpoints) != len(intake.endpoints):
        issues.append("The plan must include each runnable endpoint exactly once.")

    for planned, supplied in zip(plan.endpoints, intake.endpoints):
        method = (supplied.method or "").upper()
        label = supplied.name or supplied.path or "endpoint"
        changed = False
        if planned.endpoint_id != supplied.endpoint_id:
            issues.append(f"{label}: endpoint ID changed.")
            changed = True
        if planned.method != method:
            issues.append(
                f"{label}: method changed (expected '{method}', got '{planned.method}')."
            )
            changed = True
        if planned.path != supplied.path:
            issues.append(
                f"{label}: path changed (expected '{supplied.path}', got '{planned.path}')."
            )
            changed = True
        if changed:
            continue
        if (planned.auth_required, planned.auth_method) != (
            supplied.auth_required, supplied.auth_method
        ):
            issues.append(f"The plan changed authentication details for {label}.")

        status = planned.test_cases[0].expected_response.status
        expected = (set(supplied.expected_status_codes), {
            (item.minimum, item.maximum) for item in supplied.expected_status_ranges
        })
        actual = (set(status.codes), {
            (item.minimum, item.maximum) for item in status.ranges
        })
        if (supplied.expected_status_codes or supplied.expected_status_ranges) and actual != expected:
            issues.append(f"The baseline test changed expected statuses for {label}.")

        has_body = any(case.request.body is not None for case in planned.test_cases)
        if (
            method in BODY_METHODS
            and (supplied.request_body_required is True or supplied.request_body_schema is not None)
            and not has_body
        ):
            issues.append(f"A test for {label} is missing its required request body.")
        if supplied.request_body_required is False and has_body:
            issues.append(f"A test for {label} includes a body the user ruled out.")
        if supplied.request_body_example is not None and not any(
            case.request.body == supplied.request_body_example for case in planned.test_cases
        ):
            issues.append(f"No test preserves the supplied body example for {label}.")

        baseline = planned.test_cases[0].request
        if any(baseline.path_params.get(key) != value for key, value in supplied.path_parameter_values.items()):
            issues.append(f"The baseline test changed path values for {label}.")
        if any(baseline.query_params.get(key) != value for key, value in supplied.query_parameter_examples.items()):
            issues.append(f"The baseline test changed query values for {label}.")

        path_params = set(re.findall(r"\{([^{}]+)\}", planned.path))
        for case in planned.test_cases:
            if path_params - case.request.path_params.keys():
                issues.append(f"A test for {label} is missing a path parameter value.")
            if method in MUTATING_METHODS and case.replay_constraints.replay_policy == "safe" and not supplied.idempotency_guarantee:
                issues.append(f"A mutating test for {label} is marked safe to retry.")
            if case.replay_constraints.replay_policy == "idempotency_key_required" and not any(
                "idempotency" in name.lower() for name in case.request.headers
            ):
                issues.append(f"A test for {label} needs an idempotency-key header.")
    return issues
