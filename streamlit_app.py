"""Streamlit interface for running the API tester graph."""

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
import io
import json
import re
import sys
from pathlib import Path
from uuid import uuid4
from xml.sax.saxutils import escape

import streamlit as st
from langgraph.types import Command

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.orchestration import graph
from src.parsers.openapi_parser import parse_openapi_file

st.set_page_config(page_title="Pulse Check API", layout="centered")


def _parse_input(text: str, uploaded_file) -> tuple[str | dict | list, str]:
    if uploaded_file is not None:
        if Path(uploaded_file.name).suffix.lower() in {".yaml", ".yml"}:
            return json.loads(parse_openapi_file(uploaded_file)), "openapi"
        value = json.loads(uploaded_file.getvalue())
        if isinstance(value, dict) and ("openapi" in value or "swagger" in value):
            return json.loads(parse_openapi_file(uploaded_file)), "openapi"
        if not isinstance(value, (dict, list)):
            raise ValueError("The JSON file must contain an object or array.")
        return value, "json"

    if re.search(r"(?m)^\s*(?:openapi|swagger)\s*:", text):
        return json.loads(parse_openapi_file(io.StringIO(text))), "openapi"
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return text, "text"
    if isinstance(value, dict) and ("openapi" in value or "swagger" in value):
        return json.loads(parse_openapi_file(io.BytesIO(text.encode("utf-8")))), "openapi"
    return (value, "json") if isinstance(value, (dict, list)) else (text, "text")


def _questions(result: dict) -> list[str]:
    questions = []
    for item in result.get("__interrupt__", ()):
        value = getattr(item, "value", {})
        if isinstance(value, dict):
            questions.extend(str(question) for question in value.get("questions", []))
    return questions


def _run_graph(graph_input: dict, config: dict) -> dict:
    return asyncio.run(graph.ainvoke(graph_input, config))


def _inline_markdown(text: str) -> str:
    text = escape(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    return re.sub(r"`([^`]+)`", r'<font name="Courier">\1</font>', text)


def _report_pdf(markdown: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, Preformatted, SimpleDocTemplate, Spacer

    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm,
    )
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    body.leading = 14
    code_style = ParagraphStyle(
        "ReportCode", parent=body, fontName="Courier", fontSize=7.5,
        leading=9, backColor=colors.whitesmoke, leftIndent=6, rightIndent=6,
    )
    heading4 = ParagraphStyle(
        "ReportHeading4", parent=styles["Heading3"], fontSize=9, leading=11,
    )
    heading5 = ParagraphStyle(
        "ReportHeading5", parent=styles["Heading3"], fontSize=8, leading=10,
    )

    story = []
    code_lines = []
    in_code = False
    for line in markdown.splitlines():
        if line.startswith("```"):
            if in_code:
                story.append(Preformatted(
                    escape("\n".join(code_lines)), code_style, maxLineLength=100
                ))
                code_lines = []
            in_code = not in_code
        elif in_code:
            code_lines.append(line)
        elif not line.strip():
            story.append(Spacer(1, 4))
        elif line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            heading = line[level:].strip()
            style = {
                1: styles["Title"], 2: styles["Heading1"],
                3: styles["Heading2"], 4: heading4,
            }.get(level, heading5)
            story.append(Paragraph(_inline_markdown(heading), style))
        elif line.startswith("- "):
            story.append(Paragraph(
                _inline_markdown(line[2:]), body, bulletText="-"
            ))
        else:
            story.append(Paragraph(_inline_markdown(line), body))
    if code_lines:
        story.append(Preformatted(
            escape("\n".join(code_lines)), code_style, maxLineLength=100
        ))

    document.build(story)
    return buffer.getvalue()


def _save_result(result: dict) -> None:
    if result.get("__interrupt__"):
        st.session_state.phase = "clarification"
        st.session_state.questions = _questions(result)
        st.session_state.clarification_step += 1
    else:
        st.session_state.phase = "complete"
        st.session_state.report = result.get("report_markdown", "")
        st.session_state.run_error = result.get("workflow_error") or result.get("planner_error")


@st.cache_resource
def _run_executor() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=4)


@st.cache_resource
def _run_futures() -> dict[str, Future]:
    return {}


@st.fragment(run_every=0.5)
def _run_pending_action() -> None:
    thread_id = st.session_state.graph_config["configurable"]["thread_id"]
    futures = _run_futures()
    future = futures.get(thread_id)

    if future is None:
        action = st.session_state.pending_action
        graph_input = (
            action["input"]
            if action["kind"] == "start"
            else Command(resume=action["answer"])
        )
        try:
            future = _run_executor().submit(
                _run_graph, graph_input, st.session_state.graph_config
            )
            futures[thread_id] = future
        except Exception as error:
            st.session_state.phase = "complete"
            st.session_state.run_error = f"{type(error).__name__}: {error}"
            st.session_state.pending_action = None
            st.rerun()
            return

    if not future.done():
        st.markdown(
            '<div class="run-state" role="status">'
            '<span class="sr-only">API test in progress</span>'
            '<div class="run-track"><div class="run-bar"></div></div></div>',
            unsafe_allow_html=True,
        )
        return

    try:
        _save_result(future.result())
    except Exception as error:
        st.session_state.phase = "complete"
        st.session_state.report = ""
        st.session_state.run_error = f"{type(error).__name__}: {error}"
    finally:
        futures.pop(thread_id, None)
        st.session_state.pending_action = None
    st.rerun()


if "phase" not in st.session_state:
    st.session_state.phase = "input"
    st.session_state.run_id = 0
    st.session_state.clarification_step = 0
    st.session_state.report = ""
    st.session_state.questions = []
    st.session_state.pending_action = None

st.session_state.setdefault("pending_action", None)
st.session_state.setdefault("run_error", None)
st.session_state.setdefault("saved_api_text", "")

st.markdown("""
<style>
  .block-container { max-width: 820px; padding-top: 3rem; padding-bottom: 5rem; }
  h1 { letter-spacing: -0.04em; }
  .eyebrow { color: #176F63; font-size: .75rem; font-weight: 700;
             letter-spacing: .12em; margin-bottom: .3rem; }
  .input-guide { margin: 1.5rem 0 1.75rem; padding: 1.15rem 1.4rem;
                 border: 1px solid #DCE7E1; border-radius: 16px;
                 background: #F3F6F4; }
  .input-guide strong { display: block; margin-bottom: .5rem; }
  .input-guide ul { margin: 0; padding-left: 1.25rem; }
  .input-guide li { margin: .35rem 0; line-height: 1.45; }
  .input-guide p { margin: .75rem 0 0; font-size: .92rem; opacity: .75; }
  .run-state { margin: 1.5rem 0; padding: .75rem 0; }
  .sr-only { position: absolute; width: 1px; height: 1px; padding: 0;
             margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0);
             white-space: nowrap; border: 0; }
  .run-track { height: 5px; overflow: hidden; border-radius: 9px;
               background: rgba(128,128,128,.18); }
  .run-bar { width: 34%; height: 100%; border-radius: 9px;
             background: #176F63; animation: run-slide 1.6s ease-in-out infinite; }
  @keyframes run-slide {
    from { transform: translateX(-105%); }
    to { transform: translateX(300%); }
  }
  @media (prefers-reduced-motion: reduce) { .run-bar { animation: none; width: 100%; } }
</style>
""", unsafe_allow_html=True)

st.markdown('<div class="eyebrow">API Tester</div>', unsafe_allow_html=True)
st.title("Pulse Check API")
st.write("Check your API endpoints and review how each one responds.")
st.markdown("""
<div class="input-guide">
  <strong>Requirements</strong>
  <ul>
    <li>A valid base URL beginning with <code>http://</code> or <code>https://</code>.</li>
    <li>At least one endpoint with an HTTP method and a route beginning with <code>/</code>.
        It should also include the input format, expected output with optional functionality & status code range.</li>
  </ul>
</div>
""", unsafe_allow_html=True)

is_running = st.session_state.phase == "running"
api_text_key = f"api_text_{st.session_state.run_id}"
if is_running or api_text_key not in st.session_state:
    st.session_state[api_text_key] = st.session_state.saved_api_text

with st.form(f"api_input_{st.session_state.run_id}", border=False):
    api_text = st.text_area(
        "API details",
        placeholder="Base URL & endpoints (method, path, sample values)",
        key=api_text_key,
        height=180,
        disabled=is_running,
    )
    with st.expander("Upload custom JSON or OpenAPI instead"):
        api_file = st.file_uploader(
            "JSON, YAML, or YML file",
            type=["json", "yaml", "yml"],
            key=f"api_file_{st.session_state.run_id}",
            disabled=is_running,
        )
        st.caption("OpenAPI/Swagger documents are parsed before planning. Uploaded files take priority over text.")
    if api_file is not None:
        st.caption(f"Using uploaded file: {api_file.name}")
    input_submitted = st.form_submit_button(
        "Run again" if st.session_state.phase == "complete" else "Run API tests",
        type="primary",
        disabled=is_running,
    )

if input_submitted and st.session_state.phase != "running":
    if not api_text.strip() and api_file is None:
        st.warning("Enter API details or upload a JSON, YAML, or YML file.")
    else:
        try:
            raw_input, input_format = _parse_input(api_text.strip(), api_file)
        except (ValueError, OSError) as error:
            st.error(f"Could not read the input: {error}")
        else:
            st.session_state.saved_api_text = api_text
            st.session_state.phase = "running"
            # Hide any previous result before the graph starts running.
            st.session_state.report = ""
            st.session_state.questions = []
            st.session_state.clarification_step = 0
            st.session_state.run_error = None
            st.session_state.graph_config = {
                "configurable": {"thread_id": str(uuid4())}
            }
            st.session_state.pending_action = {
                "kind": "start",
                "input": {
                    "raw_input": raw_input,
                    "input_format": input_format,
                    "user_answers": [],
                    "test_case_results": [],
                },
            }
            st.rerun()

if st.session_state.phase == "clarification":
    thread_id = st.session_state.graph_config["configurable"]["thread_id"]
    st.subheader("More details needed")
    if st.session_state.questions:
        for question in st.session_state.questions:
            st.markdown(f"- {question}")
    else:
        st.write("Please provide the missing API details.")
    with st.form(
        f"clarification_{thread_id}_{st.session_state.clarification_step}",
        border=False,
    ):
        answer = st.text_area(
            "Your response",
            key=f"answer_{thread_id}_{st.session_state.clarification_step}",
            height=120,
        )
        submitted = st.form_submit_button("Continue")

    if submitted:
        if not answer.strip():
            st.warning("Enter a response to continue.")
        else:
            st.session_state.phase = "running"
            st.session_state.run_error = None
            st.session_state.pending_action = {
                "kind": "resume",
                "answer": answer.strip(),
            }
            st.rerun()

if st.session_state.phase == "running":
    _run_pending_action()

if st.session_state.phase == "complete":
    if st.session_state.run_error:
        st.error(st.session_state.run_error)
    if st.session_state.report:
        st.markdown(st.session_state.report)
        try:
            pdf_report = _report_pdf(st.session_state.report)
            st.download_button(
                "Download report as PDF",
                data=pdf_report,
                file_name="api_test_report.pdf",
                mime="application/pdf",
            )
        except Exception as error:
            st.error(f"Could not create the PDF report: {error}")
    elif not st.session_state.run_error:
        st.info("The graph finished without producing a report.")
