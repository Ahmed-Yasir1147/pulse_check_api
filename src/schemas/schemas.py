"""Structured intake, plan, and execution result contracts."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from src.config import CONFIG


HttpMethod = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


class ValidationIssue(BaseModel):
    field: str
    message: str
    question: str = ""
    blocking: bool = False


class StatusRange(BaseModel):
    minimum: int = Field(ge=100, le=599)
    maximum: int = Field(ge=100, le=599)

    @model_validator(mode="after")
    def check_order(self) -> StatusRange:
        if self.minimum > self.maximum:
            raise ValueError("minimum must be less than or equal to maximum")
        return self


class ExpectedStatus(BaseModel):
    codes: list[int] = Field(default_factory=list)
    ranges: list[StatusRange] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_status(self) -> ExpectedStatus:
        if not self.codes and not self.ranges:
            raise ValueError("provide at least one expected code or range")
        if any(code < 100 or code > 599 for code in self.codes):
            raise ValueError("status codes must be between 100 and 599")
        return self


class EndpointIntake(BaseModel):
    """Partial endpoint details extracted from user input."""

    endpoint_id: str | None = None
    name: str | None = None
    method: str | None = None
    path: str | None = None
    description: str | None = None
    request_body_required: bool | None = None
    request_body_schema: dict[str, Any] | None = None
    request_body_example: Any | None = None
    path_parameter_values: dict[str, Any] = Field(default_factory=dict)
    query_parameter_examples: dict[str, Any] = Field(default_factory=dict)
    auth_required: bool | None = None
    auth_method: str | None = None
    idempotency_guarantee: str | None = None
    expected_status_codes: list[int] = Field(default_factory=list)
    expected_status_ranges: list[StatusRange] = Field(default_factory=list)
    expected_response_details: str | None = None


class ApiIntakeDraft(BaseModel):
    base_url: str | None = None
    api_purpose: str | None = None
    endpoints: list[EndpointIntake] = Field(default_factory=list)


class RequestSpec(BaseModel):
    path_params: dict[str, Any] = Field(default_factory=dict)
    query_params: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body: Any | None = None


class ExpectedResponse(BaseModel):
    status: ExpectedStatus
    body_expectations: list[str] = Field(default_factory=list)
    notes: str | None = None


class ReplayConstraints(BaseModel):
    replay_policy: Literal["safe", "idempotency_key_required", "never"] = "never"
    reason: str


class TestCasePlan(BaseModel):
    test_case_id: str
    purpose: str
    request: RequestSpec
    expected_response: ExpectedResponse
    replay_constraints: ReplayConstraints
    assumptions: list[str] = Field(default_factory=list)


class ApiResponse(BaseModel):
    status_code: int | None = None
    body: Any | None = None
    error: str | None = None


class TestAttemptResult(BaseModel):
    attempt_number: int
    request: RequestSpec
    response: ApiResponse
    status_matched: bool | None = None
    evaluator_decision: Literal["retry", "stop"] | None = None
    evaluator_reason: str | None = None
    evaluator_request: RequestSpec | None = None


class EvaluatorDecision(BaseModel):
    decision: Literal["retry", "stop"]
    reason: str = Field(min_length=1)
    revised_request: RequestSpec | None = None

    @model_validator(mode="after")
    def check_request(self) -> EvaluatorDecision:
        if self.decision == "retry" and self.revised_request is None:
            raise ValueError("a retry requires revised request input")
        if self.decision == "stop" and self.revised_request is not None:
            raise ValueError("a stop decision cannot include revised request input")
        return self


class TestCaseResult(BaseModel):
    endpoint_id: str
    test_case_id: str
    outcome: Literal["passed", "failed"]
    attempts: list[TestAttemptResult]
    interpretation: str


class EndpointPlan(BaseModel):
    endpoint_id: str
    name: str | None = None
    description: str | None = None
    method: HttpMethod
    path: str
    auth_required: bool | None = None
    auth_method: str | None = None
    test_cases: list[TestCasePlan] = Field(
        min_length=1,
        max_length=CONFIG["execution"]["max_test_cases_per_endpoint"],
    )

class ApiPlan(BaseModel):
    base_url: str
    api_purpose: str = "No purpose specified"
    endpoints: list[EndpointPlan] = Field(min_length=1)
    assumptions: list[str] = Field(default_factory=list)

    @field_validator("api_purpose", mode="before")
    @classmethod
    def default_missing_purpose(cls, value: Any) -> Any:
        if value is None:
            return "No purpose specified"
        if isinstance(value, str):
            return value.strip() or "No purpose specified"
        return value
