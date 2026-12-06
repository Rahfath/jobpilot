"""Loads CV variants with pypdf and caches their extracted text and embedding vectors."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from pypdf import PdfReader

from jobpilot.core.errors import ProfileError
from jobpilot.core.models import CandidateProfile
from jobpilot.matching.embedder import Embedder


@dataclass(frozen=True)
class ResumeVariant:
    name: str
    path: Path
    text: str
    vector: NDArray[np.float32]


def extract_pdf_text(pdf_path: Path) -> str:
    """Extract and join text from all pages of a PDF."""
    reader = PdfReader(str(pdf_path))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return "\n\n".join(p for p in pages if p)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_resumes(
    profile_name: str,
    profiles_dir: Path,
    profile: CandidateProfile,
    embedder: Embedder,
    *,
    cache_dir: Path = Path("data/cache"),
) -> list[ResumeVariant]:
    """Load all CV variants for a profile, rebuilding cache entries only when a PDF changes."""
    if not profile.resumes:
        raise ProfileError(f"No resumes configured in profile '{profile_name}'.")

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"resumes_{profile_name}.json"
    cached: dict[str, dict[str, Any]] = {}
    if cache_file.is_file():
        try:
            loaded = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cached = loaded
        except (json.JSONDecodeError, OSError):
            cached = {}

    variants: list[ResumeVariant] = []
    to_embed: list[tuple[str, Path, str, str]] = []
    updated_cache: dict[str, dict[str, Any]] = {}

    for variant_name, rel_path in profile.resumes.items():
        pdf_path = profiles_dir / profile_name / rel_path
        if not pdf_path.is_file():
            raise ProfileError(f"Missing CV PDF for variant '{variant_name}': {pdf_path}")

        pdf_hash = _file_sha256(pdf_path)
        entry = cached.get(variant_name)
        if (
            isinstance(entry, dict)
            and entry.get("sha256") == pdf_hash
            and entry.get("model") == embedder.model_name
            and isinstance(entry.get("text"), str)
            and isinstance(entry.get("vector"), list)
        ):
            vec = np.asarray(entry["vector"], dtype=np.float32)
            variants.append(
                ResumeVariant(name=variant_name, path=pdf_path, text=entry["text"], vector=vec)
            )
            updated_cache[variant_name] = entry
        else:
            text = extract_pdf_text(pdf_path)
            if not text:
                raise ProfileError(f"Could not extract any text from CV PDF: {pdf_path}")
            to_embed.append((variant_name, pdf_path, pdf_hash, text))

    if to_embed:
        vectors = embedder.embed([item[3] for item in to_embed])
        for idx, (variant_name, pdf_path, pdf_hash, text) in enumerate(to_embed):
            vec = np.asarray(vectors[idx], dtype=np.float32)
            variants.append(ResumeVariant(name=variant_name, path=pdf_path, text=text, vector=vec))
            updated_cache[variant_name] = {
                "sha256": pdf_hash,
                "model": embedder.model_name,
                "text": text,
                "vector": vec.tolist(),
            }

    if to_embed or set(updated_cache) != set(cached):
        cache_file.write_text(json.dumps(updated_cache), encoding="utf-8")

    order = {name: i for i, name in enumerate(profile.resumes)}
    variants.sort(key=lambda v: order.get(v.name, 999))
    return variants
