"""Runtime enforcement verifying zero prohibited LLM/generative modules are loaded."""

from __future__ import annotations

import sys

PROHIBITED_MODULES: frozenset[str] = frozenset(
    {
        "openai",
        "anthropic",
        "google.generativeai",
        "google.genai",
        "transformers",
        "torch",
        "tensorflow",
        "langchain",
        "langchain_core",
        "llama_cpp",
        "ollama",
        "vllm",
        "litellm",
        "cohere",
        "mistralai",
        "huggingface_hub",
        "docker",
    }
)


def assert_no_prohibited_imports() -> list[str]:
    """Raise RuntimeError if any prohibited LLM/generative/Docker module is imported."""
    loaded = sorted(
        mod
        for mod in sys.modules
        if mod in PROHIBITED_MODULES
        or any(mod.startswith(f"{banned}.") for banned in PROHIBITED_MODULES)
    )
    if loaded:
        raise RuntimeError(f"prohibited runtime modules imported: {loaded}")
    return loaded
