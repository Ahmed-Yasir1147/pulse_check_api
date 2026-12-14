"""Small runtime helpers shared by graph nodes."""

import os
import re
from urllib.parse import quote

import httpx
from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI

from src.config import CONFIG
from src.schemas.schemas import ApiPlan, ApiResponse, EndpointPlan, RequestSpec
from src.utils.validator import validate_base_url


def get_gemini_model() -> ChatGoogleGenerativeAI:
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        try:
            import streamlit as st

            api_key = st.secrets.get("GEMINI_API_KEY")
        except Exception:
            api_key = None
    if not api_key:
        raise RuntimeError("Set GEMINI_API_KEY in .env or Streamlit secrets")
    return ChatGoogleGenerativeAI(
        model=CONFIG["llm"]["model"],
        api_key=api_key,
    )


def _request_url(plan: ApiPlan, endpoint: EndpointPlan, request: RequestSpec) -> str:
    path = endpoint.path
    for name in re.findall(r"\{([^{}]+)\}", path):
        if name not in request.path_params:
            raise ValueError(f"Missing path parameter value: {name}")
        path = path.replace("{" + name + "}", quote(str(request.path_params[name]), safe=""))
    if re.search(r"\{[^{}]+\}", path):
        raise ValueError("Endpoint path has an unresolved parameter")
    if not path.startswith("/"):
        raise ValueError("Endpoint path must start with /")
    return validate_base_url(plan.base_url) + path


async def hit_api(plan: ApiPlan, endpoint: EndpointPlan, request: RequestSpec) -> ApiResponse:
    """Send one planned HTTP request and capture its status and response body."""
    try:
        url = _request_url(plan, endpoint, request)
    except ValueError as error:
        return ApiResponse(error=str(error))

    try:
        async with httpx.AsyncClient(
            timeout=CONFIG["http"]["timeout_seconds"],
            follow_redirects=CONFIG["http"]["follow_redirects"],
        ) as client:
            response = await client.request(
                endpoint.method,
                url,
                params=request.query_params,
                headers=request.headers,
                **({"json": request.body} if request.body is not None else {}),
            )
    except (httpx.HTTPError, TypeError, ValueError) as error:
        return ApiResponse(error=type(error).__name__)

    try:
        body = response.json()
    except ValueError:
        body = response.text
    return ApiResponse(status_code=response.status_code, body=body)
