"""Skill vocabulary, alias matching and the user's skill list (local skills.yaml).

`have` lists skills the user can honestly claim (seeded from the resume). Matching is plain
word-boundary alias matching: deterministic and explainable. Nothing here is sent anywhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# canonical name -> aliases (all lower-case). Extend per user in skills.yaml (`vocabulary:`).
VOCAB: dict[str, tuple[str, ...]] = {
    "python": ("python",), "java": ("java",), "javascript": ("javascript", "js"),
    "typescript": ("typescript",), "c++": ("c++", "cpp"), "golang": ("golang",),
    "rust": ("rust",), "scala": ("scala",), "sql": ("sql",), ".net": (".net", "dotnet", "c#"),
    "node.js": ("node.js", "nodejs", "node js"), "react": ("react", "react.js", "reactjs"),
    "llm": ("llm", "llms", "large language model", "large language models"),
    "generative ai": ("generative ai", "genai", "gen ai", "gen-ai"),
    "rag": ("rag", "retrieval augmented generation", "retrieval-augmented generation"),
    "prompt engineering": ("prompt engineering", "prompt design"),
    "agents": ("ai agent", "ai agents", "agentic", "multi-agent", "multi agent", "autogen", "crewai"),
    "langchain": ("langchain", "langgraph"), "llamaindex": ("llamaindex", "llama index"),
    "vector database": (
        "vector database", "vector databases", "vector db", "pinecone", "weaviate", "milvus",
        "qdrant", "faiss", "chroma", "pgvector",
    ),
    "semantic search": ("semantic search", "embeddings", "embedding"),
    "openai": ("openai", "gpt-4", "gpt4", "chatgpt"),
    "fine-tuning": ("fine-tuning", "fine tuning", "finetuning", "lora", "qlora", "peft"),
    "copilot studio": ("copilot studio",),
    "nlp": ("nlp", "natural language processing"),
    "ner": ("ner", "named entity recognition"),
    "bert": ("bert",), "transformers": ("transformers", "transformer models"),
    "hugging face": ("hugging face", "huggingface"),
    "pytorch": ("pytorch", "torch"), "tensorflow": ("tensorflow", "keras"),
    "scikit-learn": ("scikit-learn", "sklearn", "scikit learn"),
    "deep learning": ("deep learning",), "machine learning": ("machine learning", "ml"),
    "computer vision": ("computer vision", "image recognition", "object detection"),
    "opencv": ("opencv",), "ocr": ("ocr", "optical character recognition", "tesseract"),
    "document intelligence": ("document intelligence", "document ai", "form recognizer", "idp"),
    "lstm": ("lstm", "bi-lstm"), "cnn": ("cnn", "convolutional neural network"),
    "mlops": ("mlops", "ml ops", "model deployment", "model serving"),
    "mlflow": ("mlflow",), "kubeflow": ("kubeflow",), "airflow": ("airflow",),
    "spark": ("apache spark", "pyspark"), "databricks": ("databricks",), "snowflake": ("snowflake",),
    "bigquery": ("bigquery",), "vertex ai": ("vertex ai",),
    "azure": ("azure",), "aws": ("aws", "amazon web services", "sagemaker", "bedrock"),
    "gcp": ("gcp", "google cloud"),
    "docker": ("docker", "containerization"), "kubernetes": ("kubernetes", "k8s"),
    "terraform": ("terraform",), "ci/cd": ("ci/cd", "cicd", "continuous integration"),
    "fastapi": ("fastapi",), "flask": ("flask",), "django": ("django",),
    "rest api": ("rest api", "rest apis", "restful"), "graphql": ("graphql",),
    "grpc": ("grpc",), "microservices": ("microservices", "micro-services"),
    "postgresql": ("postgresql", "postgres"), "mysql": ("mysql",),
    "mongodb": ("mongodb", "mongo"), "nosql": ("nosql",), "redis": ("redis",),
    "elasticsearch": ("elasticsearch", "opensearch"),
    "kafka": ("kafka",), "celery": ("celery",), "rabbitmq": ("rabbitmq",),
    "oauth": ("oauth", "oauth2"), "jwt": ("jwt",), "rbac": ("rbac",),
    "system design": ("system design", "distributed systems", "architecture design"),
    "agile": ("agile", "scrum"), "jira": ("jira",), "confluence": ("confluence",),
    "git": ("git", "github", "gitlab"), "linux": ("linux",),
    "evaluation": ("llm evaluation", "evals", "model evaluation"),
    "recommendation systems": ("recommendation system", "recommender"),
    "time series": ("time series", "forecasting", "demand forecasting"),
    "data engineering": ("data engineering", "etl", "data pipelines", "data pipeline"),
}  # fmt: skip

DEFAULT_HAVE = [
    "python", "java", ".net", "node.js", "react", "llm", "generative ai", "rag",
    "prompt engineering", "agents", "langchain", "llamaindex", "vector database",
    "semantic search", "openai", "copilot studio", "nlp", "ner", "bert", "transformers",
    "hugging face", "pytorch", "deep learning", "machine learning", "computer vision", "opencv",
    "ocr", "document intelligence", "lstm", "cnn", "mlops", "kubeflow", "bigquery", "vertex ai",
    "azure", "gcp", "docker", "fastapi", "flask", "rest api", "microservices", "postgresql",
    "mysql", "mongodb", "nosql", "sql", "kafka", "celery", "oauth", "jwt", "rbac", "system design",
    "agile", "jira", "confluence", "git", "time series",
]  # fmt: skip
DEFAULT_CORE = [
    "python", "pytorch", "llm", "generative ai", "rag", "langchain", "nlp", "agents", "fastapi",
    "azure", "hugging face", "mlops",
]  # fmt: skip


@dataclass
class SkillBook:
    have: set[str]
    core: set[str]
    vocab: dict[str, tuple[str, ...]]
    _compiled: dict[str, re.Pattern[str]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for name, aliases in self.vocab.items():
            parts = sorted({re.escape(a) for a in (name, *aliases)}, key=len, reverse=True)
            self._compiled[name] = re.compile(
                r"(?<![\w+#.])(?:" + "|".join(parts) + r")(?![\w+#])", re.I
            )

    def find(self, text: str) -> set[str]:
        """Canonical skills mentioned in `text`."""
        return {name for name, rx in self._compiled.items() if rx.search(text or "")}


def default_book() -> SkillBook:
    return SkillBook(set(DEFAULT_HAVE), set(DEFAULT_CORE), dict(VOCAB))


def default_yaml() -> str:
    have = "\n".join(f"  - {s}" for s in DEFAULT_HAVE)
    core = "\n".join(f"  - {s}" for s in DEFAULT_CORE)
    return (
        "# Local skill list for job scoring (edit freely). Only skills you can honestly claim.\n"
        "# `core` = headline skills (domain-overlap score). Names must exist in the built-in\n"
        "# vocabulary or be added under `vocabulary` with their aliases.\n"
        f"have:\n{have}\ncore:\n{core}\n"
        "vocabulary: {}   # example:  vocabulary: {dbt: [dbt, data build tool]}\n"
    )


def load_book(path: Path) -> SkillBook:
    if not path.exists():
        return default_book()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    vocab = dict(VOCAB)
    for name, aliases in (raw.get("vocabulary") or {}).items():
        vocab[str(name).lower()] = tuple(str(a).lower() for a in (aliases or [name]))
    have = {str(s).lower() for s in raw.get("have", DEFAULT_HAVE)}
    core = {str(s).lower() for s in raw.get("core", DEFAULT_CORE)}
    for s in have | core:  # a listed skill missing from the vocabulary matches by its own name
        vocab.setdefault(s, (s,))
    return SkillBook(have, core, vocab)
