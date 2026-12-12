# API Testing Agent

A LangGraph-based API testing agent. This repository contains the initial project scaffold; agent behavior and graph wiring are the next implementation steps.

## Project layout

- `src/agents/`: planner, HTTP executor, and evaluator components.
- `src/orchestration.py`: LangGraph workflow and routing.
- `src/openapi_parser.py`: Swagger/OpenAPI document parsing into the shared API schema.
- `src/schemas.py` and `src/state.py`: shared data contracts and graph state.
- `src/utils/validator.py`: deterministic input and executor-response validation.
- `src/utils/result_checker.py`: deterministic per-test assertions, including accepted status codes and ranges.
- `src/utils/helper.py`: small generic shared helpers as they become necessary.

Natural-language API descriptions will be sent to the planner. Swagger/OpenAPI documents will be parsed and normalized before planning.

## Setup

1. Create and activate a Python virtual environment.
2. Install dependencies with `pip install -r requirements.txt`.
3. Copy `.env.example` to `.env` and set the model credentials and configuration required by the implementation.

Configuration defaults are in `config.yaml`. Keep secrets in `.env`; do not commit that file.

The application entry point will be `python -m src.main` once the graph and agents are implemented.
