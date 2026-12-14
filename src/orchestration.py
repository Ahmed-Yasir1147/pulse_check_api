"""Build the API tester's parent graph and Executor/Evaluator subgraph."""

import json
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from src.agents.evaluator import evaluator_node
from src.agents.executor import executor_node
from src.agents.planner import planner_node
from src.agents.report_generator import report_generator_node
from src.schemas.state import AgentState, ExecutorState


def _ask_for_clarification(state: AgentState) -> dict[str, Any]:
    answer = interrupt({"questions": state.get("clarification_questions", [])})
    if isinstance(answer, dict) and "answer" in answer:
        answer = answer.get("answer", "")
    if isinstance(answer, (dict, list)):
        answer = json.dumps(answer, ensure_ascii=False)
    answer = str(answer or "").strip()

    if not state.get("raw_input"):
        return {"raw_input": answer, "input_format": "text", "user_answers": []}
    return {"user_answers": [*state.get("user_answers", []), answer]}


def _route_planner(state: AgentState) -> str:
    if state.get("planner_status") == "needs_clarification":
        return "clarify"
    if state.get("planner_status") == "plan_ready":
        return "execute"
    return "report"


def _route_executor(state: ExecutorState) -> str:
    status = state.get("executor_status")
    if status == "needs_evaluation":
        return "evaluate"
    if status in {"case_passed", "case_failed"}:
        return "next_case"
    if status == "complete":
        return "complete"
    return "error"


def _route_evaluator(state: ExecutorState) -> str:
    if state.get("executor_status") == "execution_error":
        return "error"
    if state.get("evaluator_decision") in {"retry", "stop"}:
        return "executor"
    return "error"


def _capture_execution_error(state: ExecutorState) -> dict[str, str]:
    return {"workflow_error": state.get("executor_error") or "Executor subgraph failed."}


def build_executor_subgraph():
    """Evaluator executor subgraph separated from main flow for reducing complexity"""
    builder = StateGraph(ExecutorState)
    builder.add_node("executor", executor_node)
    builder.add_node("evaluator", evaluator_node)
    builder.add_node("execution_error", _capture_execution_error)
    builder.add_edge(START, "executor")
    builder.add_conditional_edges(
        "executor",
        _route_executor,
        {
            "evaluate": "evaluator",
            "next_case": "executor",
            "complete": END,
            "error": "execution_error",
        },
    )
    builder.add_conditional_edges(
        "evaluator",
        _route_evaluator,
        {"executor": "executor", "error": "execution_error"},
    )
    builder.add_edge("execution_error", END)
    return builder.compile()


def build_graph(checkpointer: Any = None):
    """The parent graph which handles planner, executor & evaluator (via their subgraph) and report generator"""
    builder = StateGraph(AgentState)
    builder.add_node("planner", planner_node)
    builder.add_node("clarify", _ask_for_clarification)
    builder.add_node("executor_evaluator", build_executor_subgraph())
    builder.add_node("report", report_generator_node)
    builder.add_edge(START, "planner")
    builder.add_conditional_edges(
        "planner",
        _route_planner,
        {"clarify": "clarify", "execute": "executor_evaluator", "report": "report"},
    )
    builder.add_edge("clarify", "planner")
    builder.add_edge("executor_evaluator", "report")
    builder.add_edge("report", END)
    if checkpointer is None:
        checkpointer = InMemorySaver()
    return builder.compile(checkpointer=checkpointer)


graph = build_graph()
