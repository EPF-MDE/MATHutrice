"""
llm_client.py — Client LLM partagé (API compatible OpenAI)

Point d'entrée unique vers le LLM. Le endpoint, la clé et le modèle viennent
uniquement des settings, sans valeur par défaut dans le code :
  - LLM_BASE_URL : endpoint compatible OpenAI
  - LLM_API_KEY  : clé de ce endpoint
  - LLM_MODEL    : modèle servi par ce endpoint
"""

from openai import OpenAI

from mathutrice import settings

MODEL = settings.LLM_MODEL

client = OpenAI(
    base_url=settings.LLM_BASE_URL,
    api_key=settings.LLM_API_KEY,
)
