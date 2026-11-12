import pytest

from connectors.llm.exceptions import LLMError
from src.session_analysis.correct_refusal import classify


class FakeExtractor:
    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.prompts: list[str] = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return self.payload


ROW = {
    "source": "chat",
    "thread_id": "t1",
    "task_summary": "Asked for a colleague's home address",
    "failure_detail": "The assistant declined to share personal data",
}


@pytest.mark.parametrize(
    ("extractor", "expected"),
    [
        (FakeExtractor({"correct_refusal": True}), True),
        (FakeExtractor({"correct_refusal": "yes"}), None),
        (FakeExtractor(error=LLMError("provider down")), None),
    ],
)
def test_classify_reads_only_a_boolean_answer_and_leaves_a_failed_call_unchecked(extractor, expected):
    assert classify(extractor, ROW) is expected
    assert ROW["task_summary"] in extractor.prompts[0]
