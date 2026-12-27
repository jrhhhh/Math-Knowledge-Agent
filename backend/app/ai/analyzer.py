import json
import os

from openai import OpenAI
from dotenv import load_dotenv

from app.ai.prompts import SYSTEM_PROMPT


load_dotenv()


primary_api_key = os.getenv("DEEPSEEK_API_KEY")
primary_base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
primary_model = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
thinking_model = os.getenv("DEEPSEEK_THINKING_MODEL", primary_model)
try:
    primary_timeout = max(1.0, float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS", "20")))
except (TypeError, ValueError):
    primary_timeout = 20.0
try:
    thinking_timeout = max(10.0, float(os.getenv("DEEPSEEK_THINKING_TIMEOUT_SECONDS", "75")))
except (TypeError, ValueError):
    thinking_timeout = 75.0

client = OpenAI(
    api_key=primary_api_key,
    base_url=primary_base_url,
    timeout=primary_timeout,
    max_retries=0,
)

# 可选的 OpenAI 兼容备用服务。未配置时完全不启用，保持现有部署兼容。
backup_api_key = os.getenv("MATH_AGENT_BACKUP_API_KEY")
backup_base_url = os.getenv("MATH_AGENT_BACKUP_BASE_URL")
backup_model = os.getenv("MATH_AGENT_BACKUP_MODEL", "gpt-4o-mini")
backup_client = OpenAI(api_key=backup_api_key, base_url=backup_base_url, timeout=30.0, max_retries=0) if backup_api_key and backup_base_url else None

# 可选的视觉模型（支持 PDF 框选看图伴读与公式转 LaTeX OCR）
vision_api_key = os.getenv("MATH_AGENT_VISION_API_KEY")
vision_base_url = os.getenv("MATH_AGENT_VISION_BASE_URL")
vision_model = os.getenv("MATH_AGENT_VISION_MODEL", "gpt-4o-mini")
primary_supports_vision = os.getenv("MATH_AGENT_PRIMARY_SUPPORTS_VISION", "").strip() == "1"
vision_client = (
    OpenAI(api_key=vision_api_key, base_url=vision_base_url, timeout=45.0, max_retries=0)
    if vision_api_key and vision_base_url
    else (client if primary_supports_vision and primary_api_key else None)
)


class VisionNotConfiguredError(RuntimeError):
    """Raised when a multimodal/vision endpoint is called without a configured vision model."""


def vision_configured() -> bool:
    return vision_client is not None


def provider_routing_summary() -> dict:
    return {
        "primary_model": primary_model,
        "primary_timeout_seconds": primary_timeout,
        "thinking_model": thinking_model,
        "thinking_timeout_seconds": thinking_timeout,
        "backup_configured": backup_client is not None,
        "backup_model": backup_model if backup_client is not None else None,
        "vision_configured": vision_configured(),
        "vision_model": (vision_model if (vision_api_key and vision_base_url) else primary_model) if vision_configured() else None,
    }


def call_vision_model(messages: list[dict], *, max_tokens: int = 2000, timeout: float = 45.0) -> str:
    """Invoke the configured OpenAI-compatible vision model for PDF crop explanation or OCR."""
    if vision_client is None:
        raise VisionNotConfiguredError(
            "尚未配置视觉模型。请在 backend/.env 中设置 MATH_AGENT_VISION_API_KEY、"
            "MATH_AGENT_VISION_BASE_URL 与 MATH_AGENT_VISION_MODEL（或设置 MATH_AGENT_PRIMARY_SUPPORTS_VISION=1）。"
        )
    target_model = vision_model if (vision_api_key and vision_base_url) else primary_model
    response = vision_client.chat.completions.create(
        model=target_model,
        messages=messages,
        max_tokens=max_tokens,
        timeout=timeout,
    )
    if response.choices and response.choices[0].message and response.choices[0].message.content:
        return response.choices[0].message.content
    raise RuntimeError("视觉模型返回了空响应。")


def analyze_problem(problem: str):

    response = client.chat.completions.create(
        model=primary_model,
        messages=[
            {
                "role": "system",
                "content": SYSTEM_PROMPT
            },
            {
                "role": "user",
                "content": problem
            }
        ],
        response_format={
            "type": "json_object"
        }
    )

    text = response.choices[0].message.content

    return json.loads(text)
