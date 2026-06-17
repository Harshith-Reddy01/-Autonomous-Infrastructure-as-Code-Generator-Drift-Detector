"""LLM wrapper - Ollama local + Groq cloud."""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from config import settings

logger = logging.getLogger(__name__)


async def call_llm(prompt: str, temperature: float = 0.3, max_tokens: int = 2000) -> str:
    """Call the configured LLM backend."""
    if settings.llm_backend == "ollama":
        return await _call_ollama(prompt, temperature, max_tokens)
    elif settings.llm_backend == "groq":
        return await _call_groq(prompt, temperature, max_tokens)
    return "LLM unavailable: unknown backend"


async def _call_ollama(prompt: str, temperature: float, max_tokens: int) -> str:
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                f"{settings.ollama_url}/api/generate",
                json={
                    "model": settings.ollama_model, "prompt": prompt, "stream": False,
                    "options": {"temperature": temperature, "num_predict": max_tokens},
                },
            )
            if response.status_code == 200:
                return response.json().get("response", "")
    except Exception as e:
        logger.error(f"Ollama request failed: {e}")
    return "LLM unavailable (Ollama not responding)"


async def _call_groq(prompt: str, temperature: float, max_tokens: int) -> str:
    if not settings.groq_api_key:
        return "LLM unavailable (GROQ_API_KEY not set)"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                json={
                    "model": settings.groq_model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": temperature, "max_tokens": max_tokens,
                },
            )
            if response.status_code == 200:
                return response.json()["choices"][0]["message"]["content"]
    except Exception as e:
        logger.error(f"Groq request failed: {e}")
    return "LLM unavailable"


async def generate_summary(plan_input: str | dict, context: str = "general") -> dict[str, Any]:
    plan_str = json.dumps(plan_input if isinstance(plan_input, dict) else _try_parse(plan_input), indent=2, default=str)[:8000]
    prompts = {
        "approval": "You are summarizing a Terraform plan for approval review. Focus on risk and reversibility.",
        "drift": "You are summarizing detected infrastructure drift. Focus on what changed and potential impact.",
        "compliance": "You are summarizing a compliance violation. Focus on severity and remediation steps.",
        "general": "You are summarizing a Terraform plan for an infrastructure engineer.",
    }
    prompt = f"""{prompts.get(context, prompts['general'])}

Terraform Plan (JSON):
{plan_str}

Respond in this exact JSON format:
{{"summary": "<2-3 sentence summary>", "risk": "<LOW|MEDIUM|HIGH|CRITICAL>", "recommendations": ["<action1>", "<action2>", "<action3>"]}}"""
    raw = await call_llm(prompt, temperature=0.3, max_tokens=2000)
    parsed = _parse_json(raw)
    return {
        "summary": parsed.get("summary", raw[:500]),
        "risk_assessment": parsed.get("risk", "UNKNOWN"),
        "recommendations": parsed.get("recommendations", []),
        "model_used": settings.ollama_model if settings.llm_backend == "ollama" else settings.groq_model,
    }


async def generate_nl_query_response(db, question: str, context_resource_ids: list | None = None) -> dict[str, Any]:
    from sqlalchemy import select
    from db import Resource
    if context_resource_ids:
        query = select(Resource).where(Resource.id.in_(context_resource_ids))
    else:
        first_word = question.split()[0] if question.split() else "resource"
        query = select(Resource).where(Resource.name.ilike(f"%{first_word}%")).limit(20)
    resources = (await db.execute(query)).scalars().all()
    context_str = "\n".join(
        f"- {r.name} ({r.resource_type.value if hasattr(r.resource_type, 'value') else str(r.resource_type)}) in {r.region or 'N/A'}: {json.dumps(r.attributes, default=str)[:200]}"
        for r in resources
    )
    prompt = f"""You are a cloud infrastructure assistant. Answer based ONLY on the resources below.

Resources:
{context_str if context_str else "(no matching resources found)"}

Question: {question}

If you cannot answer, say "I don't have enough information to answer that."
Provide a clear, concise answer."""
    answer = await call_llm(prompt, temperature=0.2)
    return {"answer": answer, "sources": [r.external_id for r in resources[:5]]}


def _parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:-1]) if lines[-1].startswith("```") else "\n".join(lines[1:])
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {}


def _try_parse(text: str) -> dict:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {"raw": text}
