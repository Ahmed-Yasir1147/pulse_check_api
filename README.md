# Pulse Check API

Pulse Check API is an end-to-end API testing tool. It takes API details either via text or as swagger JSON, creates suitable test cases, runs & gives a detailed report.

## Tech stack

- **Python** for application logic
- **LangGraph** as Agentic AI framework
- **Google Gemini** (Free Tier)
- **Streamlit** for frontend
- **HTTPX** for asynchronous API requests
- **Pydantic** for intake, plan, and result contracts
- **PyYAML** for parsing Swagger/OpenAPI JSON and YAML documents
- **ReportLab** for creating downloadable PDF reports

## Architecture

```mermaid
flowchart TD
    U[User input] -->|Natural language or custom JSON| P[Planner]
    U -->|Swagger/OpenAPI JSON or YAML| O[OpenAPI parser]
    O -->|Normalized intake| P

    P --> V[Deterministic intake validation]
    V -->|Required detail missing| I[Clarification interrupt]
    I -->|User response| P
    V -->|Valid intake| PLAN[Structured test plan]

    PLAN --> E
    subgraph EE[Executor / Evaluator subgraph]
        E[Executor sends one test case] --> C{Expected status received?}
        C -->|Yes| R[Record attempt and continue]
        C -->|No| EV[Evaluator reviews request and response]
        EV -->|Safe, evidence-based retry| E
        EV -->|Stop, unsafe, or attempt limit reached| R
        R -->|More test cases| E
    end

    R -->|All test cases complete| G[Report generator]
    P -->|Planning error| G
    EE -->|Execution error| G
    G --> M[Markdown report]
    M --> UI[Streamlit result and PDF download]
```

### Main components

- **Planner** extracts API details, checks the required base URL and at least one runnable endpoint, asks for missing information, and creates up to three test cases per endpoint.
- **Executor** runs one case at a time, records each request and response, and checks the response status code deterministically.
- **Evaluator** reviews unexpected results and can recommend a corrected request when the evidence supports a system-side mistake. Retries follow each case's replay policy and are limited to three attempts by default.
- **Report generator** combines the plan, recorded attempts, and interpretations into Markdown. Streamlit also offers that report as a PDF download.
- **Validators** handle deterministic base URL, intake, plan, and status checks.
- **Parser** for parsing the OpenAPI Swagger input.

The attempt limit, test-case limit, Gemini model, and HTTP settings are configured in `config.yaml`.

## Run locally

1. Install the required depdendencies specified in `requirements.txt`.
2. Create `.env` file & add your GEMINI_API_KEY.
3. Start the Streamlit UI:

```bash
streamlit run streamlit_app.py
```

To run the terminal interface instead:

```bash
python -m src.main
```

## Deployment

Deployed on Streamlit
[Access PulseCheckAPI](https://pulsecheckapi-gu8x2izpfekfxzyqwkrjhd.streamlit.app/)

*The app currently uses free GEMINI API so it can stop giving response when quote exceeds.*
