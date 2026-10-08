from __future__ import annotations

import re
import string
from collections import Counter
from statistics import mean
from typing import Any

from nltk.stem import PorterStemmer

J_JUDGE_SOURCE = "getzep/zep-papers@4434662f9ddd0f5441df4987fdfdff13362fb055:kg_architecture_agent_memory/locomo_eval/zep_locomo_eval.py"
F1_SOURCE = "snap-research/locomo@3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376:task_eval/evaluation.py"

J_JUDGE_SYSTEM = """
        You are an expert grader that determines if answers to questions match a gold standard answer
        """

J_JUDGE_PROMPT = """
    Your task is to label an answer to a question as ’CORRECT’ or ’WRONG’. You williolw23 be given the following data:
        (1) a question (posed by one user to another user),
        (2) a ’gold’ (ground truth) answer,
        (3) a generated answer
    which you will score as CORRECT/WRONG.

    The point of the question is to ask about something one user should know about the other user based on their prior conversations.
    The gold answer will usually be a concise and short answer that includes the referenced topic, for example:
    Question: Do you remember what I got the last time I went to Hawaii?
    Gold answer: A shell necklace
    The generated answer might be much longer, but you should be generous with your grading - as long as it touches on the same topic as the gold answer, it should be counted as CORRECT.

    For time related questions, the gold answer will be a specific date, month, year, etc. The generated answer might be much longer or use relative time references (like "last Tuesday" or "next month"), but you should be generous with your grading - as long as it refers to the same date or time period as the gold answer, it should be counted as CORRECT. Even if the format differs (e.g., "May 7th" vs "7 May"), consider it CORRECT if it's the same date.

    Now it’s time for the real question:
    Question: {question}
    Gold answer: {gold_answer}
    Generated answer: {response}

    First, provide a short (one sentence) explanation of your reasoning, then finish with CORRECT or WRONG.
    Do NOT include both CORRECT and WRONG in your response, or it will break the evaluation script.

    Just return the label CORRECT or WRONG in a json format with the key as "label".
    """

J_JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"reasoning": {"type": "string"}, "label": {"type": "string", "enum": ["CORRECT", "WRONG"]}},
    "required": ["reasoning", "label"],
    "additionalProperties": False,
}

_stemmer = PorterStemmer()
_ARTICLES = re.compile(r"\b(a|an|the|and)\b")
_PUNCTUATION = set(string.punctuation)


def normalize_answer(text: str) -> str:
    text = text.replace(",", "").lower()
    text = "".join(ch for ch in text if ch not in _PUNCTUATION)
    text = _ARTICLES.sub(" ", text)
    return " ".join(text.split())


def f1_score(prediction: str, ground_truth: str) -> float:
    prediction_tokens = [_stemmer.stem(w) for w in normalize_answer(prediction).split()]
    truth_tokens = [_stemmer.stem(w) for w in normalize_answer(ground_truth).split()]
    common = Counter(prediction_tokens) & Counter(truth_tokens)
    same = sum(common.values())
    if same == 0:
        return 0.0
    precision = same / len(prediction_tokens)
    recall = same / len(truth_tokens)
    return (2 * precision * recall) / (precision + recall)


def multi_answer_f1(prediction: str, ground_truth: str) -> float:
    predictions = [p.strip() for p in prediction.split(",")]
    truths = [g.strip() for g in ground_truth.split(",")]
    return float(mean(max(f1_score(p, g) for p in predictions) for g in truths))


def locomo_f1(prediction: str, answer: str, category: int) -> float:
    if category == 3:
        answer = answer.split(";")[0].strip()
    if category == 1:
        return multi_answer_f1(prediction, answer)
    if category in (2, 3, 4):
        return f1_score(prediction, answer)
    if category == 5:
        lowered = prediction.lower()
        return 1.0 if "no information available" in lowered or "not mentioned" in lowered else 0.0
    raise ValueError(f"unknown LoCoMo category {category}")


def j_judge(extractor: Any, *, question: str, gold_answer: str, response: str) -> dict[str, Any]:
    prompt = J_JUDGE_PROMPT.format(question=question, gold_answer=gold_answer, response=response)
    raw = extractor.extract_json(
        prompt, max_tokens=400, json_schema=J_JUDGE_SCHEMA, schema_name="grade", system=J_JUDGE_SYSTEM
    )
    label = str(raw.get("label") or "").strip().upper()
    return {"correct": label == "CORRECT", "label": label, "reasoning": str(raw.get("reasoning") or "")}
