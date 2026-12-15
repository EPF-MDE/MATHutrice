from openai import OpenAI

from mathutrice import settings

MODEL = settings.LLM_MODEL

client = OpenAI(
    base_url=settings.LLM_BASE_URL,
    api_key=settings.LLM_API_KEY,
)
