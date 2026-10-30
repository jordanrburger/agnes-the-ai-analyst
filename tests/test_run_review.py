from __future__ import annotations

import asyncio

from pydantic_ai import Agent
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from app.chat.run_review import ReviewLoop, ReviewResult, digest


def _run(results: list[tuple[str, str]]) -> list:
    messages: list = [ModelRequest(parts=[UserPromptPart("How many orders?")])]
    for index, (content, outcome) in enumerate(results):
        call = f"c{index}"
        messages.append(ModelResponse(parts=[ToolCallPart("query", {"sql": f"select {index}"}, tool_call_id=call)]))
        messages.append(ModelRequest(parts=[ToolReturnPart("query", content, tool_call_id=call, outcome=outcome)]))
    messages.append(ModelResponse(parts=[TextPart("There are 42 orders.")]))
    return messages


def test_digest_keeps_every_result_whole_and_leaves_out_failed_then_oldest_never_the_last_three():
    long_result = "row," * 5_000
    whole = digest(_run([(long_result, "success")]))
    assert whole.task == "How many orders?"
    assert long_result in whole.work
    assert whole.omitted == 0

    results = [(f"error {i}" * 50, "failed") if i == 3 else (f"{i}:" + "x" * 1_000, "success") for i in range(7)]
    cut = digest(_run(results), max_chars=4_000)

    assert "error 3" not in cut.work
    assert "0:" not in cut.work
    assert all(f"{i}:" + "x" * 1_000 in cut.work for i in (4, 5, 6))
    assert cut.omitted >= 2
    assert cut.chars <= 4_000

    over = digest(_run([("y" * 3_990, "success")]), max_chars=4_000)
    assert over.omitted == 1
    assert over.chars <= 4_000


def test_a_revised_answer_gets_one_more_review_and_never_a_second_revision():
    answers = iter(["The total is 41.", "The total is 42.", "unreachable"])

    def model(messages, info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(next(answers))])

    async def review(messages, proposed: str) -> ReviewResult:
        return ReviewResult("revise", "Recount.", "reviewer", 10, 0, 1, 0.01)

    loop = ReviewLoop(review)
    agent: Agent[None, str] = Agent(FunctionModel(model), retries={"output": 2})
    agent.output_validator(loop.validate)

    result = asyncio.run(agent.run("Total?"))

    assert result.output == "The total is 42."
    assert [r.verdict for r in loop.results] == ["revise", "revise"]
    assert loop.revised is True
