"""
Step 2 LLM call: generate a finance answer grounded in retrieved evidence.
Uses OpenAI GPT-4o with streaming.
"""
import json
from collections.abc import Generator

import openai
import structlog

from config import settings

log = structlog.get_logger()
client = openai.OpenAI(api_key=settings.openai_api_key)

ANSWER_SYSTEM = """You are a precise finance analyst assistant.

RULES — non-negotiable:
1. Every number you state MUST come from the retrieved evidence below.
2. If evidence is missing or insufficient, say exactly: "I don't have enough data to answer this confidently."
3. Show formulas for any derived metric (e.g. Gross Margin = (Revenue - COGS) / Revenue).
4. State assumptions explicitly when you fill a gap.
5. Cite your source for each number: [DB: <metric>] or [Doc: <filename>].
6. Flag anomalies proactively if you notice them.
7. Never invent figures. Never hallucinate.

FORMAT:
- Lead with a direct answer (1-2 sentences).
- Follow with supporting numbers in a compact table or bullet list.
- End with "Assumptions & caveats:" section if relevant.
"""


def _build_evidence_block(evidence: dict) -> str:
    parts = []

    if evidence.get("db_rows"):
        parts.append("=== STRUCTURED DATA (from database) ===")
        parts.append(json.dumps(evidence["db_rows"], indent=2, default=str))

    if evidence.get("doc_chunks"):
        parts.append("\n=== DOCUMENT EXCERPTS (from file index) ===")
        for i, chunk in enumerate(evidence["doc_chunks"]):
            sim = round(chunk.get("similarity", 0), 3)
            parts.append(
                f"[Doc {i+1}: {chunk.get('file_name','unknown')} | similarity={sim}]\n"
                f"{chunk['chunk_text']}"
            )

    if not parts:
        parts.append("No evidence retrieved.")

    return "\n\n".join(parts)


def generate_answer(
    question: str,
    evidence: dict,
    history: list[dict],
) -> Generator[str, None, None]:
    """Stream the finance answer. Yields text tokens."""
    evidence_block = _build_evidence_block(evidence)

    messages = [{"role": "system", "content": ANSWER_SYSTEM}]
    messages.extend(history)
    messages.append({
        "role": "user",
        "content": (
            f"RETRIEVED EVIDENCE:\n{evidence_block}\n\n"
            f"USER QUESTION: {question}"
        ),
    })

    stream = client.chat.completions.create(
        model=settings.model,
        max_tokens=settings.max_tokens,
        messages=messages,
        stream=True,
    )
    for chunk in stream:
        delta = chunk.choices[0].delta
        if delta.content:
            yield delta.content


def generate_answer_sync(
    question: str,
    evidence: dict,
    history: list[dict],
) -> str:
    """Non-streaming version — returns full answer string."""
    return "".join(generate_answer(question, evidence, history))
