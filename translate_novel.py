"""Context-aware Gemini AI translator for Shadow Slave (ES) with glossary enforcement."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

from epub_builder import ChapterData, build_epub
from shadow_scraper import COVER_URL, REFERENCE_VOLUMES, USER_AGENT, fetch_chapter, slugify

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-2.5-flash"
VOL0_PATH = Path("Volumen 0_ Volumen Auxiliar.txt")

SAFETY_SETTINGS = [
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_ONLY_HIGH"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_ONLY_HIGH"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_ONLY_HIGH"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_ONLY_HIGH"},
]


class GeminiFinishError(RuntimeError):
    """Raised when Gemini terminates generation without usable content."""

    def __init__(self, finish_reason: str, message: str) -> None:
        super().__init__(message)
        self.finish_reason = finish_reason


class BlockValidationError(RuntimeError):
    """Raised when Gemini returns an invalid set of translated blocks."""


class BlockCountError(BlockValidationError):
    """Raised when Gemini returns the wrong number of translated blocks."""


class EmptyBlockError(BlockValidationError):
    """Raised when one or more translated blocks are empty."""

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "translated_title": {"type": "STRING"},
        "translated_blocks": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
        },
        "chapter_summary": {"type": "STRING"},
        "new_entities": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "english": {"type": "STRING"},
                    "spanish": {"type": "STRING"},
                    "kind": {"type": "STRING"},
                    "gender": {"type": "STRING"},
                    "note": {"type": "STRING"},
                },
                "required": ["english", "spanish", "kind", "gender"],
            },
        },
    },
    "required": ["translated_title", "translated_blocks", "chapter_summary", "new_entities"],
}

SYSTEM_INSTRUCTION = """Eres un traductor literario profesional de novelas web de fantasía oscura al español neutro/latino, optimizado para lectura en voz alta (TTS).

REGLAS OBLIGATORIAS:
1. FIDELIDAD TERMINOLÓGICA: Usa EXACTAMENTE las traducciones del glosario proporcionado. Nunca alternes sinónimos (por ejemplo, si Memory es "Recuerdo", usa SIEMPRE "Recuerdo" y nunca "Memoria"; si Flaw es "Defecto", usa SIEMPRE "Defecto").
2. PERSONAJES Y GÉNERO: Conserva sin traducir los nombres propios indicados con keep_name=true y mantén de forma estricta su género gramatical (masculino/femenino) en adjetivos, pronombres y participios, usando el contexto de capítulos previos.
3. ESTRUCTURA EXACTA: Recibirás una lista numerada de N párrafos/bloques. Debes devolver un arreglo `translated_blocks` con EXACTAMENTE N cadenas, una por cada bloque en el mismo orden, sin fusionar, dividir ni omitir ningún bloque.
4. COMILLAS ESTRICTAS (MUY IMPORTANTE):
   - Si el texto original tiene comillas dobles ("...") para diálogos hablados o citas, CONSERVA exactamente las comillas dobles ("...") en español. Ejemplo: `"Are you lost?"` -> `"¿Estás perdido?"`. NUNCA las elimines ni las reemplaces por rayas (—) o comillas angulares («»).
   - Si el texto original tiene comillas simples ('...') para pensamientos internos, CONSERVA exactamente las comillas simples ('...') en español. Ejemplo: `'What is this?'` -> `'¿Qué es esto?'`. NUNCA las elimines ni las cambies por comillas dobles.
5. MENSAJES DEL SISTEMA Y ESTILO: Traduce al español el 100% del texto (no dejes palabras comunes en inglés sin traducir salvo nombres propios con keep_name=true). Traduce los mensajes entre corchetes `[...]` conservando los corchetes. Mantén un español neutro moderno, natural y fluido para audiolibro/TTS. Adapta los modismos, sarcasmos y groserías del inglés (como "X my ass!", "bullshit", "damn") por equivalentes naturales en español actual (ej. "¡Y una mierda...!", "¡Ni hablar...!", "¡Sí, claro...!"), evitando tanto traducciones literales ("mi trasero", "mis nalgas") como expresiones anticuadas o de caricatura ("mis polainas", "caracoles", "recórcholis").
6. CONTEXTO RODANTE: Devuelve `chapter_summary` (2-3 frases breves en español con hechos clave y personajes presentes) y en `new_entities` registra únicamente personajes o términos nuevos importantes que no estaban ya en el glosario (indicando género masculino/femenino/neutro si aplica)."""


def load_api_key(cli_key: str | None) -> str:
    """Resolves Gemini API key from CLI flag, environment variable, or .env file."""
    if cli_key and cli_key.strip():
        return cli_key.strip()
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key
    env_file = Path(".env")
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            if k.strip() == "GEMINI_API_KEY":
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    return cleaned
    raise RuntimeError(
        "No se encontró GEMINI_API_KEY. Pásala con --api-key, como variable de entorno "
        "GEMINI_API_KEY, o en un archivo .env con la línea GEMINI_API_KEY=tu_clave."
    )


def load_json_dict(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {} if default is None else dict(default)


def save_json_dict(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def seed_discovered_from_glossary(glossary: dict[str, Any], context_state: dict[str, Any]) -> None:
    """Merges glossary.seed entities into context_state, normalizing field names.

    The glossary may ship `discovered_entities` (canonical seeds); context_state is the
    persistent store used at prompt time. Without this merge, a fresh context_state would
    silently lose those seeded entities.
    """
    discovered = context_state.setdefault("discovered_entities", {})
    for en_name, info in glossary.get("discovered_entities", {}).items():
        if en_name in discovered:
            continue
        spanish = str(info.get("spanish") or info.get("es") or en_name).strip()
        discovered[en_name] = {
            "spanish": spanish,
            "kind": str(info.get("kind", "character")).strip(),
            "gender": str(info.get("gender", "desconocido")).strip(),
            "note": str(info.get("note", "")).strip(),
        }


def _contains_term(haystack_lower: str, term: str) -> bool:
    pattern = r"\b" + re.escape(term.lower()) + r"\b"
    return re.search(pattern, haystack_lower) is not None


def build_glossary_prompt_section(
    glossary: dict[str, Any],
    discovered_entities: dict[str, Any],
    chapter_text_lower: str,
) -> str:
    """Selects relevant glossary entries + always-included rules for the current chapter."""
    lines: list[str] = ["=== GLOSARIO OBLIGATORIO ==="]

    lines.append("\n[Términos del sistema y mundo]")
    for en, meta in glossary.get("terminology", {}).items():
        if meta.get("always_include") or _contains_term(chapter_text_lower, en):
            note = f" ({meta['note']})" if meta.get("note") else ""
            lines.append(f"- {en} -> {meta['es']}{note}")

    lines.append("\n[Rangos humanos y jerarquía]")
    for en, meta in glossary.get("human_ranks_and_hierarchy", {}).items():
        if _contains_term(chapter_text_lower, en):
            lines.append(f"- {en} -> {meta['es']} ({meta['note']})")

    creature_ranks = [
        f"{en}={es}"
        for en, es in glossary.get("creature_ranks", {}).items()
        if _contains_term(chapter_text_lower, en)
    ]
    if creature_ranks:
        lines.append("\n[Rangos de Criaturas de Pesadilla]: " + "; ".join(creature_ranks))

    creature_classes = [
        f"{en}={es}"
        for en, es in glossary.get("creature_classes", {}).items()
        if _contains_term(chapter_text_lower, en)
    ]
    if creature_classes:
        lines.append("[Clases de Criaturas de Pesadilla]: " + "; ".join(creature_classes))

    lines.append("\n[Personajes y entidades registradas]")
    for en, meta in glossary.get("characters", {}).items():
        if meta.get("always_include") or _contains_term(chapter_text_lower, en):
            keep_label = "NO traducir nombre" if meta.get("keep_name") else "traducir según equivalente"
            note = f" | {meta['note']}" if meta.get("note") else ""
            lines.append(f"- {en} -> {meta['es']} | género: {meta['gender']} | {keep_label}{note}")

    matched_locs = [
        f"{en} -> {es}"
        for en, es in glossary.get("locations_and_factions", {}).items()
        if _contains_term(chapter_text_lower, en)
    ]
    if matched_locs:
        lines.append("\n[Lugares y facciones]")
        lines.extend(f"- {item}" for item in matched_locs)

    matched_discovered = [
        f"- {en} -> {info['spanish']} ({info.get('kind', 'entidad')}, género: {info.get('gender', 'N/A')})"
        for en, info in discovered_entities.items()
        if _contains_term(chapter_text_lower, en)
    ]
    if matched_discovered:
        lines.append("\n[Entidades detectadas en capítulos previos]")
        lines.extend(matched_discovered)

    return "\n".join(lines)


def _find_missing_quote_indices(source_texts: list[str], translated_texts: list[str]) -> list[int]:
    """Returns indices where source dialogue/thought quotes were dropped in translation."""
    missing: list[int] = []
    for idx, (src, dst) in enumerate(zip(source_texts, translated_texts)):
        src_s = src.strip()
        dst_s = dst.strip()
        has_double = src_s.count('"') >= 2
        has_single_thought = (
            (src_s.startswith("'") and src_s.endswith("'"))
            or bool(re.search(r"(?:^|[\s,(])'[^\n]{2,}?'(?:$|[\s.,!?…:;)])", src_s))
        )
        if has_double and dst_s.count('"') < 2:
            missing.append(idx)
        elif has_single_thought and dst_s.count("'") < 2:
            missing.append(idx)
    return missing


def call_gemini_translate(
    session: requests.Session,
    api_key: str,
    model: str,
    prompt_text: str,
    expected_count: int,
    source_texts: list[str] | None = None,
    temperature: float = 0.2,
    retries: int = 4,
) -> dict[str, Any]:
    """Calls Gemini REST API with structured JSON output and validates block count."""
    url = GEMINI_ENDPOINT.format(model=model)
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

    last_err: Exception | None = None
    extra_reminder = ""

    for attempt in range(retries):
        full_prompt = prompt_text + extra_reminder
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": [{"role": "user", "parts": [{"text": full_prompt}]}],
            "safetySettings": SAFETY_SETTINGS,
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
                "responseSchema": RESPONSE_SCHEMA,
            },
        }
        try:
            resp = session.post(url, headers=headers, json=payload, timeout=120)
            if resp.status_code in {429, 500, 502, 503, 504}:
                raise requests.HTTPError(f"HTTP {resp.status_code}: {resp.text[:250]}", response=resp)
            resp.raise_for_status()

            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                raise ValueError(f"Respuesta vacía de Gemini: {json.dumps(data)[:300]}")

            candidate = candidates[0]
            finish_reason = candidate.get("finishReason", "UNKNOWN")
            parts = candidate.get("content", {}).get("parts")
            if not parts:
                raise GeminiFinishError(
                    finish_reason,
                    f"Gemini terminó sin contenido (finishReason={finish_reason}).",
                )

            raw_json = parts[0]["text"]
            parsed = json.loads(raw_json)
            blocks = parsed.get("translated_blocks", [])
            if len(blocks) != expected_count:
                extra_reminder = (
                    f"\n\nRECORDATORIO CRÍTICO: El intento anterior devolvió {len(blocks)} bloques, "
                    f"pero DEBEN ser exactamente {expected_count} elementos en `translated_blocks`."
                )
                raise BlockCountError(
                    f"Conteo inválido: esperados {expected_count}, recibidos {len(blocks)}."
                )

            if any(not str(b).strip() for b in blocks):
                raise EmptyBlockError("Uno o más bloques traducidos llegaron vacíos.")

            if source_texts is not None:
                missing_q = _find_missing_quote_indices(source_texts, [str(b) for b in blocks])
                if missing_q:
                    if attempt < retries - 1:
                        sample_lines = "\n".join(
                            f"  [{i}] Original: {source_texts[i]}" for i in missing_q[:6]
                        )
                        extra_reminder = (
                            f"\n\nRECORDATORIO CRÍTICO DE COMILLAS: En los índices {[i for i in missing_q[:10]]} "
                            f"se perdieron las comillas originales. DEBES conservar comillas dobles (\"...\") en diálogos "
                            f"y comillas simples ('...') en pensamientos:\n{sample_lines}"
                        )
                        raise ValueError(f"Se perdieron comillas en {len(missing_q)} bloques (ej. {missing_q[:5]}).")
                    print(
                        f"    [AVISO] Se omitieron comillas esperadas en bloques {missing_q[:5]}; continuando.",
                        file=sys.stderr,
                    )

            return parsed
        except GeminiFinishError:
            raise
        except Exception as exc:
            last_err = exc
            if attempt < retries - 1:
                sleep_s = 2.0 * (2**attempt)
                if isinstance(exc, requests.HTTPError) and exc.response is not None:
                    ra = exc.response.headers.get("Retry-After")
                    if ra and ra.isdigit():
                        sleep_s = max(sleep_s, float(ra))
                time.sleep(min(sleep_s, 60.0))

    if isinstance(last_err, BlockValidationError):
        raise last_err
    raise RuntimeError(f"Error traduciendo con Gemini tras {retries} intentos: {last_err}")


def load_source_chapter(
    chapter_num: int,
    en_cache_dir: Path,
    session: requests.Session,
) -> ChapterData:
    """Loads English chapter from cache or fetches it from shadowslave.space if missing."""
    return fetch_chapter(session=session, chapter_num=chapter_num, cache_dir=en_cache_dir, delay=0.1)


def load_vol0_chapter(vol0_path: Path) -> ChapterData:
    """Parses `Volumen 0_ Volumen Auxiliar.txt` joining wrapped lines within paragraphs."""
    lines = vol0_path.read_text(encoding="utf-8").splitlines()
    title = lines[0].strip() if lines else "The Nightmare Spell (Volume 0)"
    blocks: list[tuple[str, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            blocks.append(("p", " ".join(buffer)))
            buffer.clear()

    for raw in lines[1:]:
        cleaned = " ".join(raw.split())
        if not cleaned:
            flush()
        elif cleaned.startswith("* "):
            flush()
            blocks.append(("p", cleaned))
        else:
            buffer.append(cleaned)
    flush()
    return ChapterData(number=0, title=title, blocks=blocks)


def _translate_in_chunks(
    source_title: str,
    block_items: list[tuple[str, str]],
    glossary_section: str,
    context_section: str,
    session: requests.Session,
    api_key: str,
    model: str,
    chunk_size: int = 25,
) -> dict[str, Any]:
    """Splits a chapter into smaller chunks when Gemini triggers RECITATION or MAX_TOKENS."""
    translated_blocks: list[str] = []
    summaries: list[str] = []
    entities: list[dict[str, str]] = []
    translated_title = source_title

    start_idx = 0
    current_size = chunk_size
    while start_idx < len(block_items):
        slice_items = block_items[start_idx : start_idx + current_size]
        numbered = "\n".join(
            f"[{i}] {text}" for i, (_, text) in enumerate(slice_items)
        )
        tail_ctx = (
            "\nFragmentos recién traducidos en este capítulo:\n" + "\n".join(translated_blocks[-4:])
            if translated_blocks
            else ""
        )
        chunk_prompt = (
            f"{glossary_section}\n"
            f"{context_section}{tail_ctx}\n\n"
            f"=== FRAGMENTO DEL CAPÍTULO A TRADUCIR ===\n"
            f"Título original: {source_title}\n"
            f"Bloques {start_idx} al {start_idx + len(slice_items) - 1} "
            f"(devuelve exactamente {len(slice_items)} elementos en `translated_blocks`, índices 0 a {len(slice_items) - 1}):\n\n"
            f"{numbered}\n"
        )
        try:
            res = call_gemini_translate(
                session=session,
                api_key=api_key,
                model=model,
                prompt_text=chunk_prompt,
                expected_count=len(slice_items),
                source_texts=[text for _, text in slice_items],
                temperature=0.35,
            )
        except GeminiFinishError as exc:
            if exc.finish_reason == "RECITATION":
                try:
                    varied_prompt = (
                        chunk_prompt
                        + "\nNOTA CRÍTICA ANTI-REPETICIÓN: No reproduzcas traducciones ni textos existentes. "
                        "Reescribe cada párrafo con tus propias palabras y una estructura de frase algo distinta, "
                        "conservando fielmente el significado, los nombres propios y el glosario. "
                        "Evita cualquier coincidencia literal con textos ya publicados."
                    )
                    res = call_gemini_translate(
                        session=session,
                        api_key=api_key,
                        model=model,
                        prompt_text=varied_prompt,
                        expected_count=len(slice_items),
                        source_texts=[text for _, text in slice_items],
                        temperature=0.75,
                    )
                except GeminiFinishError as exc2:
                    if exc2.finish_reason in {"RECITATION", "MAX_TOKENS"} and current_size > 1:
                        current_size = max(1, current_size // 3)
                        continue
                    raise
            elif exc.finish_reason == "MAX_TOKENS" and current_size > 1:
                current_size = max(1, current_size // 2)
                continue
            else:
                raise
        except BlockValidationError:
            if current_size > 1:
                current_size = max(1, current_size // 2)
                continue
            raise

        if start_idx == 0 and res.get("translated_title"):
            translated_title = res["translated_title"]
        translated_blocks.extend(res["translated_blocks"])
        if res.get("chapter_summary"):
            summaries.append(res["chapter_summary"].strip())
        entities.extend(res.get("new_entities", []))
        start_idx += len(slice_items)
        current_size = chunk_size
        time.sleep(0.3)

    return {
        "translated_title": translated_title,
        "translated_blocks": translated_blocks,
        "chapter_summary": " ".join(summaries[-2:]) if summaries else "",
        "new_entities": entities,
    }


def translate_chapter(
    source: ChapterData,
    glossary: dict[str, Any],
    context_state: dict[str, Any],
    session: requests.Session,
    api_key: str,
    model: str,
    es_cache_dir: Path,
    force: bool = False,
) -> ChapterData:
    """Translates a single ChapterData into Spanish using glossary + rolling context."""
    es_cache_file = es_cache_dir / f"ch_{source.number:04d}_es.json"
    if es_cache_file.exists() and not force:
        cached = json.loads(es_cache_file.read_text(encoding="utf-8"))
        return ChapterData(
            number=cached["number"],
            title=cached["title"],
            blocks=[(b[0], b[1]) for b in cached["blocks"]],
        )

    translatable_indices = [idx for idx, (kind, _) in enumerate(source.blocks) if kind != "hr"]
    translatable_texts = [source.blocks[idx][1] for idx in translatable_indices]

    full_source_lower = (source.title + "\n" + "\n".join(translatable_texts)).lower()
    discovered = context_state.setdefault("discovered_entities", {})
    glossary_section = build_glossary_prompt_section(glossary, discovered, full_source_lower)

    recent_summaries = context_state.get("recent_summaries", [])[-3:]
    context_section = (
        "\n=== CONTEXTO DE CAPÍTULOS ANTERIORES ===\n"
        + ("\n".join(f"- {s}" for s in recent_summaries) if recent_summaries else "(Inicio de la lectura)")
    )

    numbered_blocks = "\n".join(
        f"[{i}] {source.blocks[idx][1]}"
        for i, idx in enumerate(translatable_indices)
    )

    prompt_text = (
        f"{glossary_section}\n"
        f"{context_section}\n\n"
        f"=== CAPÍTULO A TRADUCIR ===\n"
        f"Título original: {source.title}\n"
        f"Total de bloques a traducir: {len(translatable_texts)} (índices 0 a {len(translatable_texts) - 1})\n\n"
        f"{numbered_blocks}\n"
    )

    try:
        result = call_gemini_translate(
            session=session,
            api_key=api_key,
            model=model,
            prompt_text=prompt_text,
            expected_count=len(translatable_texts),
            source_texts=translatable_texts,
        )
    except GeminiFinishError as exc:
        if exc.finish_reason not in {"RECITATION", "MAX_TOKENS"}:
            raise
        print(f"    [AVISO] Cap. {source.number}: {exc.finish_reason}; dividiendo en bloques de 25 párrafos...")
        result = _translate_in_chunks(
            source_title=source.title,
            block_items=[(source.blocks[idx][0], source.blocks[idx][1]) for idx in translatable_indices],
            glossary_section=glossary_section,
            context_section=context_section,
            session=session,
            api_key=api_key,
            model=model,
            chunk_size=25,
        )
    except BlockValidationError as exc:
        print(f"    [AVISO] Cap. {source.number}: {exc}; dividiendo en bloques de 25 párrafos...")
        result = _translate_in_chunks(
            source_title=source.title,
            block_items=[(source.blocks[idx][0], source.blocks[idx][1]) for idx in translatable_indices],
            glossary_section=glossary_section,
            context_section=context_section,
            session=session,
            api_key=api_key,
            model=model,
            chunk_size=25,
        )

    def _clean_block(text: str) -> str:
        stripped = re.sub(r"^(?:\[\d+\]\s*)?(?:\((?:p|blockquote)\)\s*)?", "", text.strip())
        return " ".join(stripped.split())

    translated_list: list[str] = result["translated_blocks"]
    final_blocks: list[tuple[str, str]] = []
    t_cursor = 0
    for kind, original_text in source.blocks:
        if kind == "hr":
            final_blocks.append(("hr", "***"))
        else:
            final_blocks.append((kind, _clean_block(translated_list[t_cursor])))
            t_cursor += 1

    translated_title = " ".join(result["translated_title"].split())
    chapter_es = ChapterData(number=source.number, title=translated_title, blocks=final_blocks)

    save_json_dict(
        es_cache_file,
        {
            "number": chapter_es.number,
            "title": chapter_es.title,
            "blocks": chapter_es.blocks,
            "chapter_summary": result.get("chapter_summary", ""),
        },
    )

    summary_entry = f"Cap. {source.number} ({translated_title}): {result.get('chapter_summary', '').strip()}"
    context_state.setdefault("recent_summaries", []).append(summary_entry)
    context_state["recent_summaries"] = context_state["recent_summaries"][-5:]

    known_lower = {
        k.lower()
        for section in ("terminology", "human_ranks_and_hierarchy", "characters", "locations_and_factions")
        for k in glossary.get(section, {})
    }
    for ent in result.get("new_entities", []):
        en_name = ent.get("english", "").strip()
        if en_name and en_name.lower() not in known_lower and en_name not in discovered:
            discovered[en_name] = {
                "spanish": ent.get("spanish", en_name).strip(),
                "kind": ent.get("kind", "character").strip(),
                "gender": ent.get("gender", "desconocido").strip(),
                "note": ent.get("note", "").strip(),
            }

    return chapter_es


def save_translated_txt(chapter: ChapterData, txt_dir: Path) -> Path:
    txt_dir.mkdir(parents=True, exist_ok=True)
    out_file = txt_dir / f"Capitulo_{chapter.number:04d}.txt"
    lines = [chapter.title, "=" * len(chapter.title), ""]
    for kind, content in chapter.blocks:
        lines.append("***" if kind == "hr" else content)
        lines.append("")
    out_file.write_text("\n".join(lines), encoding="utf-8")
    return out_file


def fetch_cover_bytes(session: requests.Session, cache_path: Path) -> bytes | None:
    if cache_path.exists():
        return cache_path.read_bytes()
    try:
        resp = session.get(COVER_URL, timeout=15)
        resp.raise_for_status()
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(resp.content)
        return resp.content
    except Exception:
        return None


def prompt_interactive() -> tuple[int, int, str, bool]:
    print("\n=== Shadow Slave Traductor IA (Gemini + Glosario) ===")
    for label, s, e in REFERENCE_VOLUMES:
        print(f"  - {label:<32} Capítulos {s} - {e}")
    print()

    while True:
        try:
            start = int(input("Capítulo inicial a traducir (ej. 1): ").strip())
            end = int(input("Capítulo final a traducir (ej. 95): ").strip())
            if start < 1 or end < start:
                print("Rango inválido.\n")
                continue
            break
        except ValueError:
            print("Ingresa números enteros válidos.\n")

    default_title = f"Shadow Slave ES (Capítulos {start}-{end})"
    title = input(f"Título del EPUB en español [{default_title}]: ").strip() or default_title
    inc_v0 = input("¿Incluir Volumen 0 (glosario introductorio) al principio? [s/N]: ").strip().lower() == "s"
    return start, end, title, inc_v0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Traduce Shadow Slave al español con Gemini API manteniendo glosario y contexto."
    )
    parser.add_argument("--start", type=int, help="Capítulo inicial (ej. 1)")
    parser.add_argument("--end", type=int, help="Capítulo final (ej. 95)")
    parser.add_argument("--title", type=str, help="Título del EPUB en español")
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL, help=f"Modelo Gemini (default: {DEFAULT_MODEL})")
    parser.add_argument("--api-key", type=str, help="Gemini API key (opcional si está en GEMINI_API_KEY o .env)")
    parser.add_argument("--glossary", type=Path, default=Path("glossary.json"), help="Ruta al archivo glossary.json")
    parser.add_argument("--en-cache", type=Path, default=Path("output/.cache"), help="Caché de capítulos en inglés")
    parser.add_argument("--output-dir", type=Path, default=Path("output_es"), help="Carpeta de salida en español")
    parser.add_argument("--delay", type=float, default=0.5, help="Pausa en segundos entre capítulos (default: 0.5)")
    parser.add_argument("--include-vol0", action="store_true", help="Incluye Volumen 0 traducido al inicio del EPUB")
    parser.add_argument("--only-vol0", action="store_true", help="Traduce únicamente el Volumen 0 a TXT")
    parser.add_argument("--no-cover", action="store_true", help="No incluir portada")
    parser.add_argument("--no-epub", action="store_true", help="Generar solo archivos TXT (sin crear .epub)")
    parser.add_argument("--force", action="store_true", help="Retraducir aunque ya exista en caché español")
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> int:
    try:
        api_key = load_api_key(args.api_key)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not args.glossary.exists():
        print(f"Error: No existe el archivo de glosario {args.glossary}", file=sys.stderr)
        return 2
    glossary = load_json_dict(args.glossary)

    out_dir: Path = args.output_dir
    es_cache_dir = out_dir / ".cache"
    context_path = out_dir / "context_state.json"
    context_state = load_json_dict(context_path, {"recent_summaries": [], "discovered_entities": {}})
    seed_discovered_from_glossary(glossary, context_state)

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    if args.only_vol0:
        if not VOL0_PATH.exists():
            print(f"Error: No se encontró {VOL0_PATH}", file=sys.stderr)
            return 2
        v0_src = load_vol0_chapter(VOL0_PATH)
        v0_es = translate_chapter(v0_src, glossary, context_state, session, api_key, args.model, es_cache_dir, args.force)
        save_json_dict(context_path, context_state)
        txt_path = save_translated_txt(v0_es, out_dir / "Volumen_0")
        print(f"Volumen 0 traducido: {txt_path.resolve()}")
        return 0

    if args.start is None or args.end is None:
        start, end, book_title, include_vol0 = prompt_interactive()
    else:
        if args.start < 1 or args.end < args.start:
            print("Error: --start debe ser >= 1 y <= --end.", file=sys.stderr)
            return 2
        start, end = args.start, args.end
        book_title = args.title or f"Shadow Slave ES (Capítulos {start}-{end})"
        include_vol0 = args.include_vol0

    book_slug = slugify(book_title)
    book_dir = out_dir / book_slug
    txt_dir = book_dir / "txt"
    epub_path = book_dir / f"{book_slug}.epub"

    translated_chapters: list[ChapterData] = []
    if include_vol0 and VOL0_PATH.exists():
        print("Traduciendo Volumen 0 (Glosario introductorio)...")
        v0_src = load_vol0_chapter(VOL0_PATH)
        v0_es = translate_chapter(v0_src, glossary, context_state, session, api_key, args.model, es_cache_dir, args.force)
        save_translated_txt(v0_es, txt_dir)
        save_json_dict(context_path, context_state)
        translated_chapters.append(v0_es)

    total = end - start + 1
    print(f"\nTraduciendo capítulos {start} al {end} ({total} capítulos) con {args.model}...")

    for idx, num in enumerate(range(start, end + 1), start=1):
        try:
            was_cached = (es_cache_dir / f"ch_{num:04d}_es.json").exists() and not args.force
            src = load_source_chapter(num, args.en_cache, session)
            ch_es = translate_chapter(
                src,
                glossary,
                context_state,
                session,
                api_key,
                args.model,
                es_cache_dir,
                args.force,
            )
            save_translated_txt(ch_es, txt_dir)
            if not was_cached:
                save_json_dict(context_path, context_state)
            translated_chapters.append(ch_es)
            tag = " (caché)" if was_cached else ""
            print(f"  [{idx}/{total}] {ch_es.title}{tag}")
            if not was_cached and args.delay > 0 and idx < total:
                time.sleep(args.delay)
        except Exception as exc:
            print(f"  [ERROR] Capítulo {num}: {exc}", file=sys.stderr)
            print("  Progreso guardado en caché; puedes volver a ejecutar para continuar.", file=sys.stderr)
            return 1

    if not args.no_epub:
        cover_bytes = None if args.no_cover else fetch_cover_bytes(session, out_dir / ".cover.webp")
        build_epub(
            output_path=epub_path,
            book_title=book_title,
            chapters=translated_chapters,
            author="Guiltythree",
            language="es",
            cover_bytes=cover_bytes,
        )

    print("\n¡Traducción completada!")
    print(f"  TXT traducidos: {txt_dir.resolve()}")
    if not args.no_epub:
        print(f"  EPUB en español: {epub_path.resolve()}")
    print(f"  Contexto/entidades guardadas: {context_path.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(parse_args(sys.argv[1:])))
