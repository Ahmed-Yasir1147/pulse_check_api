"""Run the API tester graph from a terminal."""

import asyncio
import json
from uuid import uuid4

from langgraph.types import Command

from src.orchestration import graph


def _read_prompt() -> tuple[str | dict | list, str] | None:
    prompt = input("Describe the API (or paste JSON; 'q' to quit): ").strip()
    if not prompt or prompt.lower() in {"q", "quit", "exit"}:
        return None
    try:
        value = json.loads(prompt)
    except json.JSONDecodeError:
        return prompt, "text"
    if isinstance(value, (dict, list)):
        return value, "json"
    return prompt, "text"


def _questions(interrupts: tuple) -> list[str]:
    questions = []
    for item in interrupts:
        value = getattr(item, "value", {})
        if isinstance(value, dict):
            questions.extend(value.get("questions", []))
    return questions


async def run() -> None:
    prompt = _read_prompt()
    if prompt is None:
        return

    raw_input, input_format = prompt
    config = {"configurable": {"thread_id": str(uuid4())}}
    result = await graph.ainvoke(
        {
            "raw_input": raw_input,
            "input_format": input_format,
            "user_answers": [],
            "test_case_results": [],
        },
        config,
    )

    while interrupts := result.get("__interrupt__"):
        questions = _questions(interrupts)
        if questions:
            print("\nPlease clarify:")
            for question in questions:
                print(f"- {question}")

        answer = input("Your response ('q' to quit): ").strip()
        if answer.lower() in {"q", "quit", "exit"}:
            print("Run stopped.")
            return
        if not answer:
            print("Please enter a response.")
            continue
        result = await graph.ainvoke(Command(resume=answer), config)

    error = result.get("workflow_error") or result.get("planner_error")
    if error:
        print(f"\nRun ended with an error: {error}")

    report = result.get("report_markdown")
    if report:
        print("\n" + report)
    elif not error:
        print("\nThe graph finished without producing a report.")


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("\nRun stopped.")
