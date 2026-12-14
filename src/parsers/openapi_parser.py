"""Convert an OpenAPI/Swagger file into the planner's JSON intake format."""

import json
from pathlib import Path
from typing import Any

import yaml


def parse_openapi_file(file_source: Any) -> str:
    """Read a path or uploaded JSON/YAML file and return normalized intake JSON."""
    if hasattr(file_source, "getvalue"):
        contents = file_source.getvalue()
    elif hasattr(file_source, "read"):
        if hasattr(file_source, "seek"):
            file_source.seek(0)
        contents = file_source.read()
    else:
        with Path(file_source).open(encoding="utf-8") as file:
            contents = file.read()
    try:
        spec = yaml.safe_load(contents)
    except yaml.YAMLError as error:
        raise ValueError("Could not parse the OpenAPI JSON/YAML file.") from error
    if not isinstance(spec, dict):
        raise ValueError("OpenAPI file must contain a JSON/YAML object.")
    if "openapi" not in spec and "swagger" not in spec:
        raise ValueError("File does not declare an OpenAPI or Swagger version.")

    if spec.get("swagger") == "2.0":
        host = spec.get("host")
        scheme = (spec.get("schemes") or ["https"])[0]
        base_url = f"{scheme}://{host}{spec.get('basePath', '')}" if host else None
        security_schemes = spec.get("securityDefinitions") or {}
    else:
        servers = spec.get("servers") or []
        first_server = servers[0] if servers and isinstance(servers[0], dict) else {}
        base_url = first_server.get("url")
        if base_url and ("{" in base_url or "}" in base_url):
            base_url = None
        security_schemes = (spec.get("components") or {}).get("securitySchemes") or {}

    info = spec.get("info") or {}
    purpose = ": ".join(filter(None, (info.get("title"), info.get("description")))) or None
    endpoints: list[dict[str, Any]] = []
    methods = ("get", "post", "put", "patch", "delete", "head", "options")

    for path, path_item in (spec.get("paths") or {}).items():
        if not isinstance(path_item, dict):
            continue
        shared_parameters = path_item.get("parameters") or []
        for method in methods:
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue

            parameters = {
                (item.get("in"), item.get("name")): item
                for item in shared_parameters + (operation.get("parameters") or [])
                if isinstance(item, dict) and item.get("name")
            }
            path_values: dict[str, Any] = {}
            query_values: dict[str, Any] = {}
            for (location, name), parameter in parameters.items():
                schema = parameter.get("schema") or parameter
                example = parameter.get("example")
                if example is None:
                    example = schema.get("example", schema.get("default"))
                if example is None and schema.get("enum"):
                    example = schema["enum"][0]
                if example is not None and location == "path":
                    path_values[name] = example
                elif example is not None and location == "query":
                    query_values[name] = example

            body_required = False
            body_schema = None
            body_example = None
            if "swagger" in spec:
                body_parameter = next(
                    (item for item in parameters.values() if item.get("in") == "body"), None
                )
                if body_parameter:
                    body_required = body_parameter.get("required", False)
                    body_schema = body_parameter.get("schema")
                    body_example = body_parameter.get("example")
                    if body_example is None and isinstance(body_schema, dict):
                        body_example = body_schema.get("example")
            else:
                request_body = operation.get("requestBody") or {}
                content = request_body.get("content") or {}
                media = content.get("application/json") or next(iter(content.values()), {})
                body_required = request_body.get("required", False)
                body_schema = media.get("schema")
                body_example = media.get("example")
                if body_example is None and media.get("examples"):
                    first_example = next(iter(media["examples"].values()))
                    body_example = first_example.get("value") if isinstance(first_example, dict) else None
                if body_example is None and isinstance(body_schema, dict):
                    body_example = body_schema.get("example")

            responses = operation.get("responses") or {}
            status_codes = []
            status_ranges = []
            response_details = []
            for code, response in responses.items():
                code_text = str(code).upper()
                if code_text.isdigit() and 200 <= int(code_text) <= 299:
                    status_codes.append(int(code_text))
                elif code_text == "2XX":
                    status_ranges.append({"minimum": 200, "maximum": 299})
                if (code_text.startswith("2") or code_text == "2XX") and isinstance(response, dict):
                    if response.get("description"):
                        response_details.append(response["description"])
            if not status_codes and not status_ranges:
                status_ranges = [{"minimum": 200, "maximum": 299}]

            security = operation.get("security", spec.get("security", [])) or []
            requirement = next((item for item in security if item), {})
            auth_required = bool(requirement)
            auth_method = None
            if auth_required:
                scheme_name = next(iter(requirement))
                scheme = (security_schemes or {}).get(scheme_name, {})
                if scheme.get("type") == "http":
                    auth_method = scheme.get("scheme", "http")
                elif scheme.get("type") == "apiKey":
                    auth_method = f"API key in {scheme.get('in', 'unknown')}"
                else:
                    auth_method = scheme.get("type", scheme_name)

            endpoints.append({
                "endpoint_id": f"endpoint_{len(endpoints) + 1}",
                "name": operation.get("summary") or operation.get("operationId"),
                "method": method.upper(),
                "path": path,
                "description": operation.get("description"),
                "request_body_required": body_required,
                "request_body_schema": body_schema,
                "request_body_example": body_example,
                "path_parameter_values": path_values,
                "query_parameter_examples": query_values,
                "auth_required": auth_required,
                "auth_method": auth_method,
                "idempotency_guarantee": None,
                "expected_status_codes": status_codes,
                "expected_status_ranges": status_ranges,
                "expected_response_details": "; ".join(response_details) or None,
            })

    intake = {
        "base_url": base_url,
        "api_purpose": purpose,
        "endpoints": endpoints,
    }
    return json.dumps(intake, indent=2, ensure_ascii=False, default=str)
