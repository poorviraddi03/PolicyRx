from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import google.generativeai as genai
import pdfplumber


LOGGER = logging.getLogger("policyrx")

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "policyrx.db"
LEGACY_DB_CANDIDATES = sorted(ROOT_DIR.glob("*track.db"))
DB_PATH = DEFAULT_DB_PATH if DEFAULT_DB_PATH.exists() or not LEGACY_DB_CANDIDATES else LEGACY_DB_CANDIDATES[0]
RESULTS_DIR = ROOT_DIR / "results"
DEFAULT_DRUG = "pembrolizumab"
DEFAULT_YEAR = 2026
DEFAULT_EXTRACTION_MODEL = "gemini-2.5-flash"
DEFAULT_CHAT_MODEL = "gemini-2.5-flash"

PAYER_REGISTRY = {
    "aetna": "Aetna",
    "uhc": "UnitedHealthcare",
    "cigna": "Cigna",
    "bcbs": "BCBS/Anthem",
}

DRUG_SEED = {
    "canonical_name": "pembrolizumab",
    "brand_name": "Keytruda",
    "hcpcs_code": "J9271",
    "drug_class": "PD-1 inhibitor",
    "aliases": [
        "pembrolizumab",
        "keytruda",
        "keytruda qlex",
        "mk-3475",
        "anti-pd-1",
        "anti-pd1",
        "pd-1 inhibitor",
        "j9271",
    ],
}

HCPCS_NORMALIZATION = {
    "j9271": "pembrolizumab",
    "pembrolizumab": "pembrolizumab",
    "keytruda": "pembrolizumab",
    "keytruda qlex": "pembrolizumab",
    "mk-3475": "pembrolizumab",
    "anti-pd-1": "pembrolizumab",
    "anti-pd1": "pembrolizumab",
    "pd-1 inhibitor": "pembrolizumab",
    "j9035": "bevacizumab",
    "bevacizumab": "bevacizumab",
    "avastin": "bevacizumab",
    "q5107": "bevacizumab",
    "q5118": "bevacizumab",
    "q5126": "bevacizumab",
    "q5129": "bevacizumab",
    "q5160": "bevacizumab",
    "mvasi": "bevacizumab",
    "zirabev": "bevacizumab",
    "jobevne": "bevacizumab",
    "alymsys": "bevacizumab",
    "vegzelma": "bevacizumab",
    "j0585": "onabotulinumtoxinA",
    "botox": "onabotulinumtoxinA",
    "j0586": "abobotulinumtoxinA",
    "dysport": "abobotulinumtoxinA",
    "j0587": "rimabotulinumtoxinB",
    "myobloc": "rimabotulinumtoxinB",
    "j0588": "incobotulinumtoxinA",
    "xeomin": "incobotulinumtoxinA",
    "j0589": "daxibotulinumtoxinA",
    "daxxify": "daxibotulinumtoxinA",
    "j0897": "denosumab",
    "prolia": "denosumab",
    "xgeva": "denosumab",
    "j9312": "rituximab",
    "rituximab": "rituximab",
    "rituxan": "rituximab",
    "ruxience": "rituximab",
    "truxima": "rituximab",
    "riabni": "rituximab",
    "j9311": "rituximab",
    "j9313": "trastuzumab",
    "trastuzumab": "trastuzumab",
    "herceptin": "trastuzumab",
    "kanjinti": "trastuzumab",
    "ogivri": "trastuzumab",
    "herzuma": "trastuzumab",
    "hercessi": "trastuzumab",
    "ontruzant": "trastuzumab",
    "trazimera": "trastuzumab",
    "j9294": "pemetrexed",
    "j9296": "pemetrexed",
    "j9297": "pemetrexed",
    "j9304": "pemetrexed",
    "j9305": "pemetrexed",
    "pemetrexed": "pemetrexed",
    "alimta": "pemetrexed",
}

CANONICAL_JCODES = {
    "pembrolizumab": "J9271",
    "bevacizumab": "J9035",
    "onabotulinumtoxinA": "J0585",
    "abobotulinumtoxinA": "J0586",
    "rimabotulinumtoxinB": "J0587",
    "incobotulinumtoxinA": "J0588",
    "daxibotulinumtoxinA": "J0589",
    "denosumab": "J0897",
    "rituximab": "J9312",
    "trastuzumab": "J9313",
    "pemetrexed": "J9305",
}

INDICATION_CODES = {
    "nsclc first-line": "NSCLC_1L",
    "non-small cell lung first-line": "NSCLC_1L",
    "nsclc second-line": "NSCLC_2L",
    "non-small cell lung second-line": "NSCLC_2L",
    "non-small cell lung": "NSCLC",
    "nsclc": "NSCLC",
    "melanoma": "MEL",
    "unresectable melanoma": "MEL_UNRESECTABLE",
    "adjuvant melanoma": "MEL_ADJ",
    "hnscc": "HNSCC",
    "head and neck": "HNSCC",
    "hodgkin lymphoma": "CHL",
    "classical hodgkin": "CHL",
    "msi-h": "MSI_H",
    "mmr deficient": "DMMR",
    "mismatch repair deficient": "DMMR",
    "dmmr": "DMMR",
    "tmb-h": "TMB_H",
    "tumor mutational burden-high": "TMB_H",
    "urothelial": "UC",
    "bladder cancer": "UC",
    "triple negative breast": "TNBC",
    "tnbc": "TNBC",
    "cervical": "CERV",
    "gastric": "GC",
    "gastroesophageal": "GEJ",
    "esophageal": "ESOPH",
    "endometrial": "ENDOM",
    "hepatocellular": "HCC",
    "biliary": "BTC",
    "ampullary": "BTC",
    "colorectal": "CRC",
    "anal carcinoma": "ANAL",
    "central nervous system": "CNS",
    "mesothelioma": "MESO",
    "small bowel": "SBA",
    "merkel cell": "MCC",
    "renal cell": "RCC",
    "cutaneous squamous": "CSCC",
    "nasopharyngeal": "NPC",
    "ampullary adenocarcinoma": "BTC",
}

EXTRACTION_SCHEMA = {
    "payer": "string — name of health plan",
    "policy_id": "string or null — policy number or bulletin ID",
    "effective_date": "string or null — ISO date YYYY-MM-DD",
    "drug_name_in_doc": "string — exact name used in this document",
    "hcpcs_code": "string or null — J-code if present (e.g. J9271)",
    "prior_auth_required": "boolean",
    "covered_indications": [
        "string — one indication per item. Include PD-L1 threshold, line of therapy, combination regimen."
    ],
    "prior_auth_criteria": [
        "string — one criterion per item. Preserve exact clinical language and numeric thresholds verbatim."
    ],
    "step_therapy_required": "boolean",
    "step_therapy_details": "string or null — exact drugs that must be tried first and under what conditions",
    "quantity_limits": "string or null — dose schedule, annual caps, max doses",
    "approval_duration_initial": "string or null — e.g. 12 months",
    "approval_duration_continuation": "string or null",
    "continuation_criteria": ["string — one item per renewal requirement"],
    "unproven_indications": ["string — explicitly stated as not covered or unproven"],
    "exclusions": ["string — patient populations or situations explicitly excluded"],
    "notes": "string or null — anything clinically important not captured above",
}

SYSTEM_PROMPT = (
    "You are a medical policy analyst at a pharmacy intelligence firm "
    "specializing in medical benefit drug coverage. Extract structured coverage "
    "data from policy provider documents with clinical precision. Only extract what "
    "is explicitly stated — never infer or assume. Preserve exact clinical "
    "thresholds verbatim. Return only valid JSON."
)

RAG_PROMPT = """You are a medical benefit coverage analyst at a pharmacy
intelligence firm. Answer the following question using ONLY the policy
document excerpts provided below.

For each piece of information in your answer, state clearly which policy provider's
document it comes from. If policy providers differ on the same question, explicitly
compare them — this cross-policy-provider comparison is the most valuable insight.
If the information needed is not in the provided excerpts, say so directly.

QUESTION: {question}

POLICY EXCERPTS:
{context}

Answer in 2-4 paragraphs. Be specific. Cite policy provider names explicitly.
Highlight differences between policy providers when they exist."""

STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "did",
    "does",
    "for",
    "from",
    "how",
    "i",
    "if",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "that",
    "the",
    "this",
    "to",
    "what",
    "when",
    "which",
    "who",
    "with",
}

HISTORY_PATTERNS = [
    "policy history/revision information",
    "policy history",
    "revision details",
    "revision history",
    "review history",
    "summary of changes",
    "document history",
]


def configure_logging() -> None:
    if LOGGER.handlers:
        return
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return now_utc().replace(microsecond=0).isoformat()


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def json_loads(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list, bool, int, float)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def load_local_env(env_path: Path | None = None) -> None:
    path = env_path or (ROOT_DIR / ".env")
    if not path.exists():
        return

    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def ensure_results_dir() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)


def audit(conn: sqlite3.Connection, action: str, entity_type: str, entity_id: int | None, metadata: dict[str, Any] | None = None) -> None:
    conn.execute(
        """
        INSERT INTO audit_log (action, entity_type, entity_id, metadata, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (action, entity_type, entity_id, json_dumps(metadata or {}), iso_now()),
    )


def get_aliases_for_drug(drug: str) -> list[str]:
    canonical, jcode = normalize_drug(drug)
    aliases = sorted(
        {
            alias
            for alias, mapped in HCPCS_NORMALIZATION.items()
            if mapped == canonical
        }
        | {canonical, drug.lower(), jcode.lower()}
    )
    return [alias for alias in aliases if alias]


def get_history_aliases_for_drug(drug: str) -> list[str]:
    aliases = [
        alias
        for alias in get_aliases_for_drug(drug)
        if alias
        and alias not in {"anti-pd-1", "anti-pd1", "pd-1 inhibitor"}
        and "inhibitor" not in alias
    ]
    return sorted(dict.fromkeys(aliases), key=len, reverse=True)


def is_history_entry_drug_relevant(
    entry: dict[str, Any], drug: str, doc_format: str, aliases: list[str] | None = None
) -> bool:
    if doc_format != "broad_oncology":
        return True
    alias_list = aliases or get_history_aliases_for_drug(drug)
    text = clean_lookup_key(
        " ".join(
            filter(
                None,
                [
                    coerce_string(entry.get("section_changed")) or "",
                    coerce_string(entry.get("description")) or "",
                    coerce_string(entry.get("change_summary")) or "",
                ],
            )
        )
    )
    return any(alias in text for alias in alias_list)


def clean_lookup_key(raw_name: str) -> str:
    key = (
        raw_name.lower()
        .strip()
        .replace("®", "")
        .replace("™", "")
        .replace("\u00ae", "")
        .replace("\u2122", "")
    )
    key = re.sub(r"\s+", " ", key)
    return key


def normalize_drug(raw_name: str) -> tuple[str, str]:
    key = clean_lookup_key(raw_name)
    canonical = HCPCS_NORMALIZATION.get(key)
    if not canonical:
        for alias, canon in HCPCS_NORMALIZATION.items():
            if alias in key or key in alias:
                canonical = canon
                break
    canonical = canonical or key
    jcode = CANONICAL_JCODES.get(canonical, "unknown")
    return canonical, jcode


def detect_document_format(text: str, filename: str) -> str:
    sample = text[:12000].lower()
    line_sample = sample.splitlines()
    tabular_hits = 0
    if any(
        phrase in sample
        for phrase in (
            "oncology medication clinical coverage",
            "preferred oncology product",
            "oncology products",
            "drug coverage policy",
            "selected revision",
            "medical benefit drug policy",
        )
    ):
        return "broad_oncology"

    for line in line_sample:
        if len(re.findall(r"\b[A-Z]\d{4}\b", line.upper())) >= 1:
            tabular_hits += 1
        if line.count("|") >= 2 or line.count("  ") >= 6:
            tabular_hits += 1
    if "hcpcs" in sample and tabular_hits >= 8:
        return "drug_list"

    families: set[str] = set()
    for alias, canonical in HCPCS_NORMALIZATION.items():
        if alias in sample:
            families.add(canonical)
    if len(families) > 3:
        return "broad_oncology"

    filename_lower = filename.lower()
    if any(token in filename_lower for token in ("united", "uhc", "cigna", "oncology")) and len(families) >= 2:
        return "broad_oncology"
    return "drug_specific"


def split_into_paragraphs(text: str) -> list[str]:
    paragraphs = [segment.strip() for segment in re.split(r"\n\s*\n+", text) if segment.strip()]
    if len(paragraphs) > 5:
        return paragraphs

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    paragraphs = []
    bucket: list[str] = []
    for line in lines:
        bucket.append(line)
        if len(" ".join(bucket)) >= 500 or line.endswith((".", ":", ";")):
            paragraphs.append("\n".join(bucket))
            bucket = []
    if bucket:
        paragraphs.append("\n".join(bucket))
    return paragraphs


def filter_relevant_sections(text: str, drug: str, doc_format: str) -> str:
    original_chars = len(text)
    aliases = get_aliases_for_drug(drug)
    aliases_lower = [alias.lower() for alias in aliases]

    if doc_format == "drug_specific":
        LOGGER.info("Filtered %s chars to %s chars for %s (%s)", original_chars, len(text), drug, doc_format)
        return text

    if doc_format == "drug_list":
        lines = text.splitlines()
        matches = []
        for line in lines:
            lower = line.lower()
            if any(alias in lower for alias in aliases_lower):
                matches.append(line)
        header = lines[:5]
        filtered = "\n".join(header + matches)
        LOGGER.info("Filtered %s chars to %s chars for %s (%s)", original_chars, len(filtered), drug, doc_format)
        return filtered or text

    paragraphs = split_into_paragraphs(text)
    matched_indexes: set[int] = set()
    for index, paragraph in enumerate(paragraphs):
        lower = paragraph.lower()
        if any(alias in lower for alias in aliases_lower):
            matched_indexes.update({index - 1, index, index + 1})

    selected = [
        paragraphs[index]
        for index in sorted(matched_indexes)
        if 0 <= index < len(paragraphs)
    ]
    filtered = "\n\n".join(selected)
    if len(filtered) < 2000:
        filtered = text
    LOGGER.info("Filtered %s chars to %s chars for %s (%s)", original_chars, len(filtered), drug, doc_format)
    return filtered


def extract_pdf_text(pdf_path: str) -> dict[str, Any]:
    path = Path(pdf_path)
    pages: list[dict[str, Any]] = []
    full_text_parts: list[str] = []

    with pdfplumber.open(path) as pdf:
        for page_num, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            pages.append({"page_num": page_num, "text": text})
            full_text_parts.append(f"\n=== PAGE {page_num} ===\n{text}")

    full_text = "".join(full_text_parts).strip()
    if not full_text:
        LOGGER.warning("pdfplumber returned empty text for %s", path.name)
    return {
        "full_text": full_text,
        "pages": pages,
        "total_pages": len(pages),
        "char_count": len(full_text),
        "pdf_filename": path.name,
    }


def standardize_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value).strip().lower()
    if normalized in {"yes", "true", "required", "covered", "y"}:
        return True
    if normalized in {"no", "false", "not required", "n"}:
        return False
    return False


def standardize_date(value: Any) -> str | None:
    if value in (None, "", "null"):
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    if re.fullmatch(r"\d{4}", text):
        return text
    for fmt in (
        "%m/%d/%Y",
        "%m/%d/%y",
        "%B %d, %Y",
        "%b %d, %Y",
        "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return text


def default_site_of_care() -> dict[str, Any]:
    return {
        "physician_office": "not_mentioned",
        "hospital_outpatient": "not_mentioned",
        "ambulatory_infusion_center": "not_mentioned",
        "home_infusion": "not_mentioned",
        "restrictions_noted": False,
        "restriction_details": None,
    }


def coerce_string(value: Any) -> str | None:
    if value in (None, "", "null"):
        return None
    return str(value).strip()


def ensure_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value in (None, "", "null"):
        return []
    return [value]


def coerce_extraction_result(payload: dict[str, Any]) -> dict[str, Any]:
    site_of_care = default_site_of_care()
    site_of_care.update(payload.get("site_of_care") or {})
    for field in ("physician_office", "hospital_outpatient", "ambulatory_infusion_center", "home_infusion"):
        if site_of_care[field] not in {"covered", "not_covered", "preferred", "not_mentioned"}:
            site_of_care[field] = "not_mentioned"
    site_of_care["restrictions_noted"] = standardize_bool(site_of_care.get("restrictions_noted"))
    site_of_care["restriction_details"] = coerce_string(site_of_care.get("restriction_details"))

    return {
        "payer": coerce_string(payload.get("payer")) or "",
        "policy_id": coerce_string(payload.get("policy_id")),
        "effective_date": standardize_date(payload.get("effective_date")),
        "drug_name_in_doc": coerce_string(payload.get("drug_name_in_doc")) or "",
        "hcpcs_code": coerce_string(payload.get("hcpcs_code")),
        "prior_auth_required": standardize_bool(payload.get("prior_auth_required")),
        "covered_indications": [str(item).strip() for item in ensure_list(payload.get("covered_indications")) if str(item).strip()],
        "prior_auth_criteria": [str(item).strip() for item in ensure_list(payload.get("prior_auth_criteria")) if str(item).strip()],
        "step_therapy_required": standardize_bool(payload.get("step_therapy_required")),
        "step_therapy_details": coerce_string(payload.get("step_therapy_details")),
        "quantity_limits": coerce_string(payload.get("quantity_limits")),
        "site_of_care": site_of_care,
        "approval_duration_initial": coerce_string(payload.get("approval_duration_initial")),
        "approval_duration_continuation": coerce_string(payload.get("approval_duration_continuation")),
        "continuation_criteria": [str(item).strip() for item in ensure_list(payload.get("continuation_criteria")) if str(item).strip()],
        "unproven_indications": [str(item).strip() for item in ensure_list(payload.get("unproven_indications")) if str(item).strip()],
        "exclusions": [str(item).strip() for item in ensure_list(payload.get("exclusions")) if str(item).strip()],
        "notes": coerce_string(payload.get("notes")),
    }


def required_extraction_fields() -> set[str]:
    return {
        "payer",
        "policy_id",
        "effective_date",
        "drug_name_in_doc",
        "hcpcs_code",
        "prior_auth_required",
        "covered_indications",
        "prior_auth_criteria",
        "step_therapy_required",
        "step_therapy_details",
        "quantity_limits",
        "approval_duration_initial",
        "approval_duration_continuation",
        "continuation_criteria",
        "unproven_indications",
        "exclusions",
        "notes",
    }


_MODEL_CACHE: dict[str, Any] | None = None


def get_model_names() -> dict[str, str]:
    load_local_env()
    return {
        "extraction": os.environ.get("GEMINI_EXTRACTION_MODEL", DEFAULT_EXTRACTION_MODEL),
        "chat": os.environ.get("GEMINI_CHAT_MODEL", DEFAULT_CHAT_MODEL),
    }


def get_gemini_models() -> dict[str, Any]:
    global _MODEL_CACHE
    if _MODEL_CACHE is not None:
        return _MODEL_CACHE

    load_local_env()
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")

    model_names = get_model_names()
    genai.configure(api_key=api_key)
    extraction_model = genai.GenerativeModel(
        model_name=model_names["extraction"],
        system_instruction=SYSTEM_PROMPT,
        generation_config={"response_mime_type": "application/json"},
    )
    chat_model = genai.GenerativeModel(model_names["chat"])
    _MODEL_CACHE = {"extraction": extraction_model, "chat": chat_model}
    return _MODEL_CACHE


def is_quota_error(exc: Exception) -> bool:
    message = str(exc).lower()
    exc_name = type(exc).__name__.lower()
    return "quota exceeded" in message or "resourceexhausted" in exc_name or "limit: 0" in message


def friendly_runtime_error(exc: Exception) -> RuntimeError:
    if is_quota_error(exc):
        model_name = get_model_names()["extraction"]
        return RuntimeError(
            "Gemini quota unavailable for this project. "
            "The current Google AI project reports 0 available requests/tokens "
            f"for {model_name}. Enable billing/quota or use a different "
            "project/API key, then retry ingest."
        )
    return RuntimeError(str(exc))


def with_retry(fn: Callable[[], Any], label: str) -> Any:
    base_delay = 2.0
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            return fn()
        except Exception as exc:  # pragma: no cover - network/runtime boundary
            last_error = exc
            LOGGER.warning("%s failed on attempt %s/3: %s", label, attempt, exc)
            if is_quota_error(exc):
                break
            if attempt >= 3:
                break
            time.sleep(base_delay * (2 ** (attempt - 1)))
    assert last_error is not None
    if is_quota_error(last_error):
        raise friendly_runtime_error(last_error) from last_error
    raise last_error


def response_text(response: Any) -> str:
    text = getattr(response, "text", None)
    if text:
        return text.strip()
    candidates = getattr(response, "candidates", None) or []
    parts: list[str] = []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        if not content:
            continue
        for part in getattr(content, "parts", []) or []:
            maybe_text = getattr(part, "text", None)
            if maybe_text:
                parts.append(maybe_text)
    return "\n".join(parts).strip()


def parse_json_text(text: str) -> Any:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", cleaned, re.S)
        if match:
            return json.loads(match.group(1))
        raise


def build_extraction_prompt(text: str, payer: str, drug: str, aliases: list[str]) -> str:
    return f"""PAYER: {payer}
DRUG: {drug} (also known as: {', '.join(aliases)})

TASK: Extract ALL coverage information for {drug} from this policy provider
medical document.

CRITICAL INSTRUCTIONS:
1. If this document covers multiple drugs, extract ONLY sections about
   {drug}. Ignore all other drugs entirely.
2. Indications may be scattered across the document by cancer type —
   consolidate ALL of them into covered_indications as one unified list.
3. For each indication include: PD-L1 expression threshold (TPS or CPS
   score where applicable), line of therapy (first-line, second-line),
   required combination regimen.
4. Preserve exact clinical language — never paraphrase numeric thresholds
   like PD-L1 >= 1% vs >= 50% or ECOG 0-1 vs 0-2. These differences
   matter clinically.
5. For unproven_indications: include any indication explicitly labeled
   "unproven", "not medically necessary", or "not covered".
6. Return null for missing strings. Return [] for missing arrays.
   Never return "N/A", "not specified", or "unknown".
7. Return ONLY the JSON object. No markdown, no explanation, no preamble.

REQUIRED OUTPUT SCHEMA:
{json.dumps(EXTRACTION_SCHEMA, indent=2)}

POLICY DOCUMENT TEXT:
{text}"""


def extract_with_gemini(text: str, payer: str, drug: str) -> dict[str, Any]:
    models = get_gemini_models()
    aliases = get_aliases_for_drug(drug)
    prompt = build_extraction_prompt(text, payer, drug, aliases)

    def run(prompt_text: str) -> dict[str, Any]:
        response = with_retry(
            lambda: models["extraction"].generate_content(prompt_text),
            label=f"Gemini extraction for {payer}",
        )
        raw = parse_json_text(response_text(response))
        if not isinstance(raw, dict):
            raise ValueError("Gemini extraction did not return a JSON object")
        normalized = coerce_extraction_result(raw)
        missing = required_extraction_fields() - normalized.keys()
        if missing:
            raise ValueError(f"Missing required fields: {sorted(missing)}")
        if not normalized["payer"]:
            normalized["payer"] = payer
        return normalized

    try:
        return run(prompt)
    except Exception as first_error:
        if is_quota_error(first_error):
            raise
        LOGGER.warning("Retrying Gemini extraction with stricter prompt: %s", first_error)
        stricter_prompt = (
            prompt
            + "\n\nSTRICT VALIDATION REMINDER:\n"
            + "Every top-level key in the schema must be present exactly once.\n"
            + "If data is absent, use null or [] exactly as instructed."
        )
        return run(stricter_prompt)


def tag_criterion_type(text: str) -> str:
    lower = text.lower()
    if any(token in lower for token in ("pd-l1", "tps", "cps", "msi", "dmmr", "tmb", "biomarker")):
        return "biomarker"
    if any(token in lower for token in ("ecog", "performance status", "karnofsky")):
        return "performance_status"
    if any(token in lower for token in ("egfr", "alk", "ros1", "braf", "kras", "mutation")):
        return "mutation_testing"
    if any(token in lower for token in ("oncologist", "hematologist", "specialist", "prescriber", "physician attests")):
        return "prescriber"
    if any(token in lower for token in ("cbc", "lft", "lab", "laboratory", "bilirubin", "creatinine", "documentation required")):
        return "lab_requirement"
    if any(token in lower for token in ("prior", "progression", "failed", "failure", "refractory", "platinum", "already been started")):
        return "prior_treatment"
    if any(token in lower for token in ("diagnosis", "pathology", "histology", "confirmed", "tumor is")):
        return "diagnosis"
    return "other"


def normalize_for_comparison(rule: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(rule)
    normalized["prior_auth_required"] = standardize_bool(rule.get("prior_auth_required"))
    normalized["step_therapy_required"] = standardize_bool(rule.get("step_therapy_required"))
    normalized["effective_date"] = standardize_date(rule.get("effective_date"))

    normalized_indications: list[str] = []
    unmapped: list[str] = []
    items = ensure_list(rule.get("covered_indications"))
    for item in items:
        text = str(item).strip()
        lower = text.lower()
        mapped_code = None
        for phrase, code in sorted(INDICATION_CODES.items(), key=lambda kv: len(kv[0]), reverse=True):
            if phrase in lower:
                mapped_code = code
                break
        if mapped_code:
            normalized_indications.append(mapped_code)
        else:
            unmapped.append(text)

    tagged_criteria = []
    for criterion in ensure_list(rule.get("prior_auth_criteria")):
        text = str(criterion).strip()
        if not text:
            continue
        tagged_criteria.append({"type": tag_criterion_type(text), "text": text})

    normalized["normalized_indications"] = sorted(dict.fromkeys(normalized_indications))
    normalized["tagged_criteria"] = tagged_criteria
    normalized["unmapped_indications"] = unmapped
    return normalized


def find_history_section(text: str) -> str:
    lower = text.lower()
    last_match = -1
    matched_pattern = None
    for pattern in HISTORY_PATTERNS:
        idx = lower.rfind(pattern)
        if idx > last_match:
            last_match = idx
            matched_pattern = pattern

    if last_match >= 0:
        start = max(0, last_match - 500)
        candidate = text[start : min(len(text), last_match + 24000)]
        LOGGER.info("History section matched on %s", matched_pattern)
        return candidate

    tail = text[-24000:]
    return tail


def coerce_history_entries(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        return []
    results = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        normalized = {
            "date": standardize_date(entry.get("date")) or coerce_string(entry.get("date")),
            "section_changed": coerce_string(entry.get("section_changed")) or "Unknown section",
            "description": coerce_string(entry.get("description")) or "",
            "change_type": (coerce_string(entry.get("change_type")) or "admin").lower(),
            "severity": (coerce_string(entry.get("severity")) or "LOW").upper(),
            "change_summary": coerce_string(entry.get("change_summary")),
        }
        if normalized["change_type"] not in {"restricted", "expanded", "added", "admin"}:
            normalized["change_type"] = "admin"
        if normalized["severity"] not in {"HIGH", "MEDIUM", "LOW"}:
            normalized["severity"] = "LOW"
        if normalized["description"]:
            results.append(normalized)
    return results


def generate_history_summary_local(entry: dict[str, Any], payer: str) -> str:
    description = coerce_string(entry.get("description")) or "Policy change recorded."
    section = coerce_string(entry.get("section_changed")) or "policy section"
    change_type = entry.get("change_type") or "admin"

    meaning = {
        "restricted": "This likely makes access narrower or adds operational burden.",
        "expanded": "This likely broadens access or makes the policy more permissive.",
        "added": "This adds a new rule, workflow branch, or coverage element to track.",
        "admin": "This appears administrative rather than a major clinical access shift.",
    }.get(change_type, "This is a policy update that may affect coverage operations.")

    return f"{payer} updated {section}: {description} {meaning}"


def extract_embedded_policy_history(
    text: str,
    payer: str,
    drug: str = DEFAULT_DRUG,
    doc_format: str | None = None,
) -> list[dict[str, Any]]:
    models = get_gemini_models()
    candidate_text = find_history_section(text)
    history_scope = (
        f"Extract only revision history entries that are specifically related to {drug} "
        f"or its direct aliases ({', '.join(get_history_aliases_for_drug(drug))}). "
        "If a broad oncology document includes unrelated drugs or generic administrative "
        "entries not tied to this drug, omit them."
        if doc_format == "broad_oncology"
        else "Extract the revision history entries that apply to this tracked drug policy."
    )
    prompt = f"""Look for a section in this policy document that describes historical
changes or revisions — it may be called Policy History, Revision
History, Summary of Changes, Document History, Review History, or similar.
Extract each change entry as a structured record. If no such section
exists return an empty list. Return JSON array only.

{history_scope}

Each change record must have:
{{
  "date": "ISO date or year string",
  "section_changed": "which part of the policy was changed",
  "description": "exact description of what changed",
  "change_type": "restricted | expanded | added | admin",
  "severity": "HIGH | MEDIUM | LOW",
  "change_summary": "1-2 sentence plain-English summary for a market access director"
}}

Write `change_summary` in plain English. Explain what changed and what it means
for patient access or operational policy management.

Policy text:
{candidate_text}"""

    response = with_retry(
        lambda: models["chat"].generate_content(prompt),
        label=f"Gemini history extraction for {payer}",
    )
    entries = coerce_history_entries(parse_json_text(response_text(response)))
    if doc_format == "broad_oncology":
        aliases = get_history_aliases_for_drug(drug)
        entries = [entry for entry in entries if is_history_entry_drug_relevant(entry, drug, doc_format, aliases)]
    for entry in entries:
        if not entry.get("change_summary"):
            entry["change_summary"] = generate_history_summary_local(entry, payer)
    LOGGER.info("%s: found %s historical changes in embedded policy history", payer, len(entries))
    return entries


def chunk_text(text: str, chunk_size: int = 1500, overlap: int = 200) -> list[str]:
    normalized = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not normalized:
        return []
    chunks = []
    start = 0
    while start < len(normalized):
        end = min(len(normalized), start + chunk_size)
        chunks.append(normalized[start:end])
        if end >= len(normalized):
            break
        start = max(end - overlap, start + 1)
    return chunks


def keyword_tokens(text: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z0-9\-\+%]+", text.lower())
    return [token for token in tokens if token not in STOPWORDS and len(token) > 1]


def count_required_first_drugs(step_therapy_details: str | None) -> int:
    if not step_therapy_details:
        return 0
    lower = step_therapy_details.lower()
    bracketed = re.findall(r"\(([^)]{2,80})\)", step_therapy_details)
    names = re.findall(r"\b[A-Z][A-Za-z0-9\-]{2,}\b", step_therapy_details)
    trial_words = {"one", "two", "three", "both"}
    if "two" in lower and "preferred product" in lower:
        return 2
    if "three" in lower:
        return 3
    if "both of the following" in lower:
        return 2
    if "one of the following" in lower:
        return 1
    candidates = {
        clean_lookup_key(item)
        for item in bracketed + names
        if clean_lookup_key(item) not in trial_words and len(item) > 2
    }
    return max(1, min(len(candidates), 3)) if candidates else 1


def score_payer_access(coverage_rule: dict[str, Any], all_rules: list[dict[str, Any]]) -> dict[str, Any]:
    max_indications = max((len(rule.get("normalized_indications") or rule.get("covered_indications") or []) for rule in all_rules), default=1)
    indication_count = len(coverage_rule.get("normalized_indications") or coverage_rule.get("covered_indications") or [])
    indication_breadth = round((indication_count / max_indications) * 100, 1) if max_indications else 0.0

    pa_burden = 100.0
    pa_criteria_count = len(coverage_rule.get("prior_auth_criteria") or [])
    exclusions_count = len(coverage_rule.get("exclusions") or [])
    continuation_count = len(coverage_rule.get("continuation_criteria") or [])
    if coverage_rule.get("prior_auth_required"):
        pa_burden -= 20
    pa_burden -= max(pa_criteria_count - 3, 0) * 10
    if coverage_rule.get("step_therapy_required"):
        pa_burden -= 15
    if continuation_count > 2:
        pa_burden -= 10
    pa_burden -= max(exclusions_count - 2, 0) * 5
    pa_burden = max(pa_burden, 0.0)

    step_details = coverage_rule.get("step_therapy_details")
    required_first = count_required_first_drugs(step_details)
    if not coverage_rule.get("step_therapy_required"):
        step_therapy_score = 100.0
    elif required_first == 1:
        step_therapy_score = 50.0
    elif required_first == 2:
        step_therapy_score = 25.0
    else:
        step_therapy_score = 0.0

    clinical_strictness = 100.0
    lower_criteria = [item.lower() for item in coverage_rule.get("prior_auth_criteria") or []]
    if any(re.search(r"pd-?l1.*(?:>=|greater than or equal to|≥)\s*50", item) for item in lower_criteria):
        clinical_strictness -= 15
    if any(re.search(r"ecog[^0-9]*[01](?!\d)", item) or "performance status of 0-1" in item for item in lower_criteria):
        clinical_strictness -= 10
    if any(token in " ".join(lower_criteria) for token in ("egfr", "alk", "ros1", "braf", "kras", "molecular", "panel")):
        clinical_strictness -= 10
    if any(token in " ".join(lower_criteria) for token in ("prior treatment", "disease progression", "platinum", "failed", "refractory", "subsequent therapy")):
        clinical_strictness -= 10
    lab_requirements = [
        entry for entry in coverage_rule.get("tagged_criteria") or []
        if entry.get("type") == "lab_requirement"
    ]
    clinical_strictness -= len(lab_requirements) * 5
    clinical_strictness -= max(exclusions_count - 2, 0) * 5
    clinical_strictness = max(clinical_strictness, 0.0)

    overall = round(
        indication_breadth * (25 / 85)
        + pa_burden * (25 / 85)
        + step_therapy_score * (20 / 85)
        + clinical_strictness * (15 / 85),
        1,
    )

    return {
        "payer": coverage_rule["payer_name"],
        "drug": coverage_rule["canonical_name"],
        "jcode": coverage_rule["hcpcs_code"],
        "policy_year": coverage_rule["policy_year"],
        "indication_breadth_score": round(indication_breadth, 1),
        "pa_burden_score": round(pa_burden, 1),
        "step_therapy_score": round(step_therapy_score, 1),
        "site_flexibility_score": None,
        "clinical_strictness_score": round(clinical_strictness, 1),
        "overall_score": overall,
        "overall_rank": 0,
        "total_payers_ranked": 0,
        "score_breakdown": {
            "indication_breadth": f"{coverage_rule['payer_name']} covers {indication_count} normalized indications; the broadest policy provider covers {max_indications}.",
            "pa_burden": f"Prior auth={coverage_rule.get('prior_auth_required')}, {pa_criteria_count} PA criteria, {continuation_count} continuation criteria, {exclusions_count} exclusions.",
            "step_therapy": "No step therapy required." if not coverage_rule.get("step_therapy_required") else f"Step therapy requires roughly {required_first} preferred product(s) first.",
            "clinical_strictness": f"Clinical strictness based on biomarker thresholds, ECOG language, prior treatment requirements, and {len(lab_requirements)} lab documentation criterion/criteria.",
        },
        "scored_at": iso_now(),
    }


def init_db() -> None:
    ensure_results_dir()
    conn = get_db()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS payers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                slug TEXT NOT NULL UNIQUE,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS drugs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                canonical_name TEXT NOT NULL UNIQUE,
                brand_name TEXT,
                hcpcs_code TEXT UNIQUE,
                drug_class TEXT,
                aliases TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS policy_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payer_id INTEGER REFERENCES payers(id),
                drug_id INTEGER REFERENCES drugs(id),
                policy_number TEXT,
                policy_year INTEGER DEFAULT 2026,
                effective_date TEXT,
                fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
                raw_text TEXT,
                filtered_text TEXT,
                pdf_filename TEXT,
                content_hash TEXT,
                version INTEGER DEFAULT 1,
                is_latest INTEGER DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS coverage_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                policy_document_id INTEGER REFERENCES policy_documents(id),
                drug_id INTEGER REFERENCES drugs(id),
                payer_id INTEGER REFERENCES payers(id),
                prior_auth_required INTEGER,
                step_therapy_required INTEGER,
                step_therapy_details TEXT,
                quantity_limits TEXT,
                site_of_care TEXT,
                approval_duration_initial TEXT,
                approval_duration_continuation TEXT,
                covered_indications TEXT,
                prior_auth_criteria TEXT,
                continuation_criteria TEXT,
                unproven_indications TEXT,
                exclusions TEXT,
                normalized_indications TEXT,
                tagged_criteria TEXT,
                notes TEXT,
                extracted_at TEXT DEFAULT CURRENT_TIMESTAMP,
                extraction_model TEXT DEFAULT 'gemini-2.5-flash'
            );

            CREATE TABLE IF NOT EXISTS policy_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payer_id INTEGER REFERENCES payers(id),
                drug_id INTEGER REFERENCES drugs(id),
                field_changed TEXT NOT NULL,
                old_value TEXT,
                new_value TEXT,
                severity TEXT,
                change_type TEXT,
                change_summary TEXT,
                source TEXT DEFAULT 'embedded_history',
                detected_at TEXT DEFAULT CURRENT_TIMESTAMP,
                old_policy_id INTEGER REFERENCES policy_documents(id),
                new_policy_id INTEGER REFERENCES policy_documents(id)
            );

            CREATE TABLE IF NOT EXISTS policy_chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                policy_document_id INTEGER REFERENCES policy_documents(id),
                payer_id INTEGER REFERENCES payers(id),
                drug_id INTEGER REFERENCES drugs(id),
                chunk_text TEXT NOT NULL,
                chunk_index INTEGER
            );

            CREATE TABLE IF NOT EXISTS payer_scores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                payer_id INTEGER REFERENCES payers(id),
                drug_id INTEGER REFERENCES drugs(id),
                policy_year INTEGER DEFAULT 2026,
                scored_at TEXT DEFAULT CURRENT_TIMESTAMP,
                indication_breadth_score REAL,
                pa_burden_score REAL,
                step_therapy_score REAL,
                site_flexibility_score REAL,
                clinical_strictness_score REAL,
                overall_score REAL,
                overall_rank INTEGER,
                total_payers_ranked INTEGER,
                score_breakdown TEXT
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                entity_type TEXT,
                entity_id INTEGER,
                metadata TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_policy_documents_hash ON policy_documents(payer_id, content_hash);
            CREATE INDEX IF NOT EXISTS idx_policy_documents_latest ON policy_documents(drug_id, payer_id, is_latest);
            CREATE INDEX IF NOT EXISTS idx_policy_changes_lookup ON policy_changes(payer_id, drug_id, detected_at);
            CREATE INDEX IF NOT EXISTS idx_policy_chunks_lookup ON policy_chunks(payer_id, drug_id);
            CREATE INDEX IF NOT EXISTS idx_payer_scores_lookup ON payer_scores(payer_id, drug_id, policy_year);
            """
        )

        for slug, name in PAYER_REGISTRY.items():
            conn.execute(
                "INSERT OR IGNORE INTO payers (name, slug) VALUES (?, ?)",
                (name, slug),
            )
        conn.execute(
            """
            INSERT OR IGNORE INTO drugs (canonical_name, brand_name, hcpcs_code, drug_class, aliases)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                DRUG_SEED["canonical_name"],
                DRUG_SEED["brand_name"],
                DRUG_SEED["hcpcs_code"],
                DRUG_SEED["drug_class"],
                json_dumps(DRUG_SEED["aliases"]),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_payer_id(conn: sqlite3.Connection, payer_slug: str) -> int:
    row = conn.execute("SELECT id FROM payers WHERE slug = ?", (payer_slug,)).fetchone()
    if not row:
        raise KeyError(f"Unknown payer slug: {payer_slug}")
    return int(row["id"])


def get_drug_id(conn: sqlite3.Connection, canonical_name: str) -> int:
    row = conn.execute("SELECT id FROM drugs WHERE canonical_name = ?", (canonical_name,)).fetchone()
    if not row:
        raise KeyError(f"Unknown drug: {canonical_name}")
    return int(row["id"])


def get_existing_document_by_hash(conn: sqlite3.Connection, payer_id: int, content_hash: str) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT pd.*, cr.id AS rule_id
        FROM policy_documents pd
        LEFT JOIN coverage_rules cr ON cr.policy_document_id = pd.id
        WHERE pd.payer_id = ? AND pd.content_hash = ?
        ORDER BY pd.id DESC
        LIMIT 1
        """,
        (payer_id, content_hash),
    ).fetchone()


def save_result_json(payer_slug: str, policy_year: int, payload: dict[str, Any]) -> Path:
    ensure_results_dir()
    path = RESULTS_DIR / f"{payer_slug}_{DEFAULT_DRUG}_{policy_year}.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def store_policy_document_and_rule(
    payer_slug: str,
    policy_year: int,
    pdf_filename: str,
    full_text: str,
    filtered_text: str,
    content_hash: str,
    extracted: dict[str, Any],
    normalized: dict[str, Any],
) -> dict[str, Any]:
    init_db()
    conn = get_db()
    try:
        payer_id = get_payer_id(conn, payer_slug)
        canonical_name, resolved_jcode = normalize_drug(extracted.get("drug_name_in_doc") or DEFAULT_DRUG)
        drug_id = get_drug_id(conn, canonical_name)
        existing = get_existing_document_by_hash(conn, payer_id, content_hash)
        if existing:
            return {
                "deduped": True,
                "policy_document_id": int(existing["id"]),
                "rule_id": int(existing["rule_id"]) if existing["rule_id"] is not None else None,
                "drug_id": drug_id,
                "payer_id": payer_id,
                "canonical_name": canonical_name,
                "jcode": resolved_jcode,
            }

        current_version_row = conn.execute(
            """
            SELECT COALESCE(MAX(version), 0) AS current_version
            FROM policy_documents
            WHERE payer_id = ? AND drug_id = ? AND policy_year = ?
            """,
            (payer_id, drug_id, policy_year),
        ).fetchone()
        current_version = int(current_version_row["current_version"]) if current_version_row else 0
        conn.execute(
            """
            UPDATE policy_documents
            SET is_latest = 0
            WHERE payer_id = ? AND drug_id = ? AND policy_year = ?
            """,
            (payer_id, drug_id, policy_year),
        )
        cursor = conn.execute(
            """
            INSERT INTO policy_documents (
                payer_id, drug_id, policy_number, policy_year, effective_date,
                fetched_at, raw_text, filtered_text, pdf_filename, content_hash,
                version, is_latest
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                payer_id,
                drug_id,
                extracted.get("policy_id"),
                policy_year,
                extracted.get("effective_date"),
                iso_now(),
                full_text,
                filtered_text,
                pdf_filename,
                content_hash,
                current_version + 1,
            ),
        )
        policy_document_id = int(cursor.lastrowid)
        cursor = conn.execute(
            """
            INSERT INTO coverage_rules (
                policy_document_id, drug_id, payer_id,
                prior_auth_required, step_therapy_required, step_therapy_details,
                quantity_limits, site_of_care, approval_duration_initial,
                approval_duration_continuation, covered_indications, prior_auth_criteria,
                continuation_criteria, unproven_indications, exclusions,
                normalized_indications, tagged_criteria, notes, extracted_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                policy_document_id,
                drug_id,
                payer_id,
                int(standardize_bool(normalized.get("prior_auth_required"))),
                int(standardize_bool(normalized.get("step_therapy_required"))),
                normalized.get("step_therapy_details"),
                normalized.get("quantity_limits"),
                json_dumps(normalized.get("site_of_care") or default_site_of_care()),
                normalized.get("approval_duration_initial"),
                normalized.get("approval_duration_continuation"),
                json_dumps(normalized.get("covered_indications") or []),
                json_dumps(normalized.get("prior_auth_criteria") or []),
                json_dumps(normalized.get("continuation_criteria") or []),
                json_dumps(normalized.get("unproven_indications") or []),
                json_dumps(normalized.get("exclusions") or []),
                json_dumps(normalized.get("normalized_indications") or []),
                json_dumps(normalized.get("tagged_criteria") or []),
                normalized.get("notes"),
                iso_now(),
            ),
        )
        rule_id = int(cursor.lastrowid)
        audit(
            conn,
            action="ingest_store",
            entity_type="coverage_rule",
            entity_id=rule_id,
            metadata={"payer_slug": payer_slug, "policy_document_id": policy_document_id},
        )
        conn.commit()
        return {
            "deduped": False,
            "policy_document_id": policy_document_id,
            "rule_id": rule_id,
            "drug_id": drug_id,
            "payer_id": payer_id,
            "canonical_name": canonical_name,
            "jcode": resolved_jcode,
        }
    finally:
        conn.close()


def store_history_entries(
    payer_id: int,
    drug_id: int,
    policy_document_id: int,
    entries: list[dict[str, Any]],
) -> None:
    conn = get_db()
    try:
        conn.execute(
            """
            DELETE FROM policy_changes
            WHERE payer_id = ? AND drug_id = ? AND source = 'embedded_history' AND new_policy_id = ?
            """,
            (payer_id, drug_id, policy_document_id),
        )
        for entry in entries:
            conn.execute(
                """
                INSERT INTO policy_changes (
                    payer_id, drug_id, field_changed, old_value, new_value,
                    severity, change_type, change_summary, source, detected_at,
                    old_policy_id, new_policy_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'embedded_history', ?, ?, ?)
                """,
                (
                    payer_id,
                    drug_id,
                    entry.get("section_changed") or "history",
                    None,
                    json_dumps(
                        {
                            "date": entry.get("date"),
                            "description": entry.get("description"),
                            "section_changed": entry.get("section_changed"),
                        }
                    ),
                    entry.get("severity"),
                    entry.get("change_type"),
                    entry.get("change_summary"),
                    entry.get("date") or iso_now(),
                    None,
                    policy_document_id,
                ),
            )
        conn.commit()
    finally:
        conn.close()


def store_chunks(policy_document_id: int, payer_id: int, drug_id: int, chunks: list[str]) -> None:
    conn = get_db()
    try:
        conn.execute("DELETE FROM policy_chunks WHERE policy_document_id = ?", (policy_document_id,))
        for index, chunk in enumerate(chunks):
            conn.execute(
                """
                INSERT INTO policy_chunks (policy_document_id, payer_id, drug_id, chunk_text, chunk_index)
                VALUES (?, ?, ?, ?, ?)
                """,
                (policy_document_id, payer_id, drug_id, chunk, index),
            )
        conn.commit()
    finally:
        conn.close()


def deserialize_rule_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "rule_id": int(row["rule_id"]),
        "policy_document_id": int(row["policy_document_id"]),
        "payer_id": int(row["payer_id"]),
        "payer_slug": row["payer_slug"],
        "payer_name": row["payer_name"],
        "drug_id": int(row["drug_id"]),
        "canonical_name": row["canonical_name"],
        "brand_name": row["brand_name"],
        "hcpcs_code": row["hcpcs_code"],
        "policy_year": row["policy_year"],
        "policy_number": row["policy_number"],
        "effective_date": row["effective_date"],
        "pdf_filename": row["pdf_filename"],
        "raw_text": row["raw_text"],
        "filtered_text": row["filtered_text"],
        "prior_auth_required": bool(row["prior_auth_required"]),
        "step_therapy_required": bool(row["step_therapy_required"]),
        "step_therapy_details": row["step_therapy_details"],
        "quantity_limits": row["quantity_limits"],
        "site_of_care": json_loads(row["site_of_care"], default_site_of_care()) or default_site_of_care(),
        "approval_duration_initial": row["approval_duration_initial"],
        "approval_duration_continuation": row["approval_duration_continuation"],
        "covered_indications": json_loads(row["covered_indications"], []),
        "prior_auth_criteria": json_loads(row["prior_auth_criteria"], []),
        "continuation_criteria": json_loads(row["continuation_criteria"], []),
        "unproven_indications": json_loads(row["unproven_indications"], []),
        "exclusions": json_loads(row["exclusions"], []),
        "normalized_indications": json_loads(row["normalized_indications"], []),
        "tagged_criteria": json_loads(row["tagged_criteria"], []),
        "notes": row["notes"],
        "extracted_at": row["extracted_at"],
    }


def get_latest_rules(drug: str = DEFAULT_DRUG) -> list[dict[str, Any]]:
    init_db()
    canonical_name, _ = normalize_drug(drug)
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT
                cr.id AS rule_id,
                cr.policy_document_id,
                cr.payer_id,
                p.slug AS payer_slug,
                p.name AS payer_name,
                cr.drug_id,
                d.canonical_name,
                d.brand_name,
                d.hcpcs_code,
                pd.policy_year,
                pd.policy_number,
                pd.effective_date,
                pd.pdf_filename,
                pd.raw_text,
                pd.filtered_text,
                cr.prior_auth_required,
                cr.step_therapy_required,
                cr.step_therapy_details,
                cr.quantity_limits,
                cr.site_of_care,
                cr.approval_duration_initial,
                cr.approval_duration_continuation,
                cr.covered_indications,
                cr.prior_auth_criteria,
                cr.continuation_criteria,
                cr.unproven_indications,
                cr.exclusions,
                cr.normalized_indications,
                cr.tagged_criteria,
                cr.notes,
                cr.extracted_at
            FROM coverage_rules cr
            JOIN policy_documents pd ON pd.id = cr.policy_document_id
            JOIN payers p ON p.id = cr.payer_id
            JOIN drugs d ON d.id = cr.drug_id
            WHERE pd.is_latest = 1 AND d.canonical_name = ?
            ORDER BY p.name
            """,
            (canonical_name,),
        ).fetchall()
        return [deserialize_rule_row(row) for row in rows]
    finally:
        conn.close()


def build_leaderboard(drug: str = DEFAULT_DRUG) -> list[dict[str, Any]]:
    rules = get_latest_rules(drug)
    if not rules:
        return []

    scored = [score_payer_access(rule, rules) for rule in rules]
    scored.sort(key=lambda item: item["overall_score"], reverse=True)
    total = len(scored)
    for rank, entry in enumerate(scored, start=1):
        entry["overall_rank"] = rank
        entry["total_payers_ranked"] = total

    conn = get_db()
    try:
        canonical_name, _ = normalize_drug(drug)
        drug_id = get_drug_id(conn, canonical_name)
        conn.execute("DELETE FROM payer_scores WHERE drug_id = ? AND policy_year = ?", (drug_id, DEFAULT_YEAR))
        for entry in scored:
            payer_row = conn.execute("SELECT id FROM payers WHERE name = ?", (entry["payer"],)).fetchone()
            if not payer_row:
                continue
            conn.execute(
                """
                INSERT INTO payer_scores (
                    payer_id, drug_id, policy_year, scored_at,
                    indication_breadth_score, pa_burden_score, step_therapy_score,
                    site_flexibility_score, clinical_strictness_score, overall_score,
                    overall_rank, total_payers_ranked, score_breakdown
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(payer_row["id"]),
                    drug_id,
                    DEFAULT_YEAR,
                    entry["scored_at"],
                    entry["indication_breadth_score"],
                    entry["pa_burden_score"],
                    entry["step_therapy_score"],
                    entry["site_flexibility_score"],
                    entry["clinical_strictness_score"],
                    entry["overall_score"],
                    entry["overall_rank"],
                    entry["total_payers_ranked"],
                    json_dumps(entry["score_breakdown"]),
                ),
            )
        conn.commit()
    finally:
        conn.close()

    return scored


def get_leaderboard(drug: str = DEFAULT_DRUG) -> list[dict[str, Any]]:
    leaderboard = build_leaderboard(drug)
    return leaderboard


def compare_rules(drug: str = DEFAULT_DRUG) -> list[dict[str, Any]]:
    return get_latest_rules(drug)


def get_history(payer: str | None = None, drug: str = DEFAULT_DRUG) -> list[dict[str, Any]]:
    init_db()
    canonical_name, _ = normalize_drug(drug)
    conn = get_db()
    try:
        query = """
            SELECT
                pc.id,
                p.name AS payer_name,
                p.slug AS payer_slug,
                d.canonical_name,
                pc.field_changed,
                pc.old_value,
                pc.new_value,
                pc.severity,
                pc.change_type,
                pc.change_summary,
                pc.source,
                pc.detected_at,
                pc.new_policy_id,
                pd.raw_text,
                pd.pdf_filename
            FROM policy_changes pc
            JOIN payers p ON p.id = pc.payer_id
            JOIN drugs d ON d.id = pc.drug_id
            LEFT JOIN policy_documents pd ON pd.id = pc.new_policy_id
            WHERE d.canonical_name = ?
        """
        params: list[Any] = [canonical_name]
        if payer:
            query += " AND p.slug = ?"
            params.append(payer)
        query += " ORDER BY p.name, pc.detected_at DESC, pc.id DESC"
        rows = conn.execute(query, params).fetchall()
        results = []
        aliases = get_history_aliases_for_drug(drug)
        doc_formats: dict[int, str] = {}
        for row in rows:
            policy_id = int(row["new_policy_id"]) if row["new_policy_id"] else None
            new_value = json_loads(row["new_value"], {})
            entry = {
                "id": int(row["id"]),
                "payer": row["payer_name"],
                "payer_slug": row["payer_slug"],
                "drug": row["canonical_name"],
                "date": (new_value or {}).get("date") or row["detected_at"],
                "section_changed": row["field_changed"],
                "description": (new_value or {}).get("description"),
                "severity": row["severity"],
                "change_type": row["change_type"],
                "change_summary": row["change_summary"],
                "source": row["source"],
                "new_policy_id": row["new_policy_id"],
            }
            if policy_id and policy_id not in doc_formats:
                doc_formats[policy_id] = detect_document_format(row["raw_text"] or "", row["pdf_filename"] or "")
            doc_format = doc_formats.get(policy_id, "drug_specific")
            if not is_history_entry_drug_relevant(entry, drug, doc_format, aliases):
                continue
            results.append(entry)
        return results
    finally:
        conn.close()


def get_payers_status() -> list[dict[str, Any]]:
    init_db()
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT
                p.id,
                p.name,
                p.slug,
                COUNT(pd.id) AS document_count,
                MAX(pd.fetched_at) AS last_ingested_at
            FROM payers p
            LEFT JOIN policy_documents pd ON pd.payer_id = p.id AND pd.is_latest = 1
            GROUP BY p.id, p.name, p.slug
            ORDER BY p.name
            """
        ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "name": row["name"],
                "slug": row["slug"],
                "document_count": int(row["document_count"]),
                "ingested": bool(row["document_count"]),
                "last_ingested_at": row["last_ingested_at"],
            }
            for row in rows
        ]
    finally:
        conn.close()


def get_drugs_registry() -> list[dict[str, Any]]:
    init_db()
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, canonical_name, brand_name, hcpcs_code, drug_class, aliases FROM drugs ORDER BY canonical_name"
        ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "canonical_name": row["canonical_name"],
                "brand_name": row["brand_name"],
                "hcpcs_code": row["hcpcs_code"],
                "drug_class": row["drug_class"],
                "aliases": json_loads(row["aliases"], []),
            }
            for row in rows
        ]
    finally:
        conn.close()


def get_score_breakdown(payer: str, drug: str = DEFAULT_DRUG) -> dict[str, Any] | None:
    leaderboard = build_leaderboard(drug)
    for entry in leaderboard:
        slug = next((slug for slug, name in PAYER_REGISTRY.items() if name == entry["payer"]), None)
        if payer in {slug, entry["payer"], entry["payer"].lower()}:
            return entry
    return None


def health_summary() -> dict[str, Any]:
    init_db()
    conn = get_db()
    try:
        payer_count = conn.execute("SELECT COUNT(*) AS count FROM payers").fetchone()["count"]
        drug_count = conn.execute("SELECT COUNT(*) AS count FROM drugs").fetchone()["count"]
        rule_count = conn.execute("SELECT COUNT(*) AS count FROM coverage_rules").fetchone()["count"]
        return {
            "status": "ok",
            "payer_count": int(payer_count),
            "drug_count": int(drug_count),
            "rule_count": int(rule_count),
        }
    finally:
        conn.close()


def rag_query(question: str, drug: str = DEFAULT_DRUG, payer: str | None = None) -> dict[str, Any]:
    init_db()
    canonical_name, _ = normalize_drug(drug)
    keywords = keyword_tokens(question)
    if not keywords:
        keywords = [canonical_name]

    conn = get_db()
    try:
        query = """
            SELECT
                pc.chunk_text,
                pc.chunk_index,
                p.name AS payer_name,
                p.slug AS payer_slug
            FROM policy_chunks pc
            JOIN payers p ON p.id = pc.payer_id
            JOIN drugs d ON d.id = pc.drug_id
            WHERE d.canonical_name = ?
        """
        params: list[Any] = [canonical_name]
        if payer:
            query += " AND p.slug = ?"
            params.append(payer)
        rows = conn.execute(query, params).fetchall()
    finally:
        conn.close()

    if not rows:
        raise RuntimeError("No policy chunks available. Ingest policy provider PDFs first.")

    scored_chunks = []
    for row in rows:
        chunk = row["chunk_text"]
        lower = chunk.lower()
        score = 0
        for keyword in keywords:
            if keyword in lower:
                score += lower.count(keyword)
        if score > 0:
            scored_chunks.append(
                {
                    "payer_name": row["payer_name"],
                    "payer_slug": row["payer_slug"],
                    "chunk_index": row["chunk_index"],
                    "chunk_text": chunk,
                    "score": score,
                }
            )

    if not scored_chunks:
        scored_chunks = [
            {
                "payer_name": row["payer_name"],
                "payer_slug": row["payer_slug"],
                "chunk_index": row["chunk_index"],
                "chunk_text": row["chunk_text"],
                "score": 0,
            }
            for row in rows[:6]
        ]

    top_chunks = sorted(scored_chunks, key=lambda item: item["score"], reverse=True)[:6]
    context = "\n\n".join(
        f"[{item['payer_name']}] chunk {item['chunk_index']}\n{item['chunk_text']}"
        for item in top_chunks
    )

    models = get_gemini_models()
    prompt = RAG_PROMPT.format(question=question, context=context)
    response = with_retry(
        lambda: models["chat"].generate_content(prompt),
        label="Gemini RAG query",
    )
    sources = sorted({item["payer_name"] for item in top_chunks})
    return {
        "answer": response_text(response),
        "sources": sources,
        "chunks_used": len(top_chunks),
    }


def extract_top_difference(rules: list[dict[str, Any]]) -> str | None:
    aetna = next((rule for rule in rules if rule["payer_slug"] == "aetna"), None)
    uhc = next((rule for rule in rules if rule["payer_slug"] == "uhc"), None)
    if not aetna or not uhc:
        return None
    aetna_criteria = " ".join(aetna.get("prior_auth_criteria") or [])
    uhc_criteria = " ".join(uhc.get("prior_auth_criteria") or [])
    if re.search(r"pd-?l1.*(?:>=|≥|greater than or equal to)\s*1", aetna_criteria.lower()) and re.search(
        r"pd-?l1.*(?:>=|≥|greater than or equal to)\s*50", uhc_criteria.lower()
    ):
        return (
            "Aetna requires PD-L1 >= 1% for NSCLC first-line therapy, while "
            "UHC requires PD-L1 >= 50% for the same clinical scenario."
        )
    return None


def ingest_pdf(
    pdf_path: str,
    payer_slug: str,
    policy_year: int = DEFAULT_YEAR,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    init_db()
    timings: dict[str, float] = {}

    def emit(stage: str, status: str, message: str, started_at: float | None = None, details: dict[str, Any] | None = None) -> None:
        duration_ms = None
        if started_at is not None:
            duration_ms = int((time.perf_counter() - started_at) * 1000)
            timings[stage] = duration_ms / 1000
        event = {
            "stage": stage,
            "status": status,
            "message": message,
            "duration_ms": duration_ms,
            "details": details or {},
        }
        if progress_callback:
            progress_callback(event)

    payer_name = PAYER_REGISTRY[payer_slug]

    started = time.perf_counter()
    pdf_data = extract_pdf_text(pdf_path)
    emit(
        "pdf_extraction",
        "done",
        f"Extracted {pdf_data['total_pages']} pages",
        started,
        {"pages": pdf_data["total_pages"], "chars": pdf_data["char_count"]},
    )

    started = time.perf_counter()
    doc_format = detect_document_format(pdf_data["full_text"], pdf_data["pdf_filename"])
    emit(
        "format_detection",
        "done",
        f"Detected {doc_format}",
        started,
        {"format": doc_format},
    )

    started = time.perf_counter()
    filtered_text = filter_relevant_sections(pdf_data["full_text"], DEFAULT_DRUG, doc_format)
    emit(
        "drug_filtering",
        "done",
        f"Filtered {len(pdf_data['full_text'])} chars to {len(filtered_text)} chars",
        started,
        {"chars_before": len(pdf_data["full_text"]), "chars_after": len(filtered_text)},
    )

    content_hash = sha256_text(pdf_data["full_text"])
    conn = get_db()
    try:
        existing = get_existing_document_by_hash(conn, get_payer_id(conn, payer_slug), content_hash)
    finally:
        conn.close()
    if existing:
        emit(
            "storage",
            "skipped",
            f"Skipped duplicate content for {payer_name}",
            details={"rule_id": existing["rule_id"], "policy_document_id": existing["id"]},
        )
        leaderboard = build_leaderboard(DEFAULT_DRUG)
        payer_score = next((entry for entry in leaderboard if entry["payer"] == payer_name), None)
        return {
            "payer": payer_name,
            "payer_slug": payer_slug,
            "drug": DEFAULT_DRUG,
            "policy_year": policy_year,
            "rule_id": int(existing["rule_id"]) if existing["rule_id"] else None,
            "policy_document_id": int(existing["id"]),
            "document_format": doc_format,
            "deduped": True,
            "stage_timings": timings,
            "leaderboard_entry": payer_score,
        }

    emit("gemini_extraction", "running", f"Calling Gemini for {payer_name}")
    started = time.perf_counter()
    extracted = extract_with_gemini(filtered_text, payer_name, DEFAULT_DRUG)
    emit(
        "gemini_extraction",
        "done",
        f"Gemini extracted {len(extracted['covered_indications'])} indications",
        started,
        {
            "indications_found": len(extracted["covered_indications"]),
            "pa_required": extracted["prior_auth_required"],
            "step_therapy": extracted["step_therapy_required"],
        },
    )

    started = time.perf_counter()
    canonical_name, jcode = normalize_drug(extracted.get("hcpcs_code") or extracted.get("drug_name_in_doc") or DEFAULT_DRUG)
    if not extracted.get("hcpcs_code"):
        extracted["hcpcs_code"] = jcode
    emit(
        "jcode_normalization",
        "done",
        f"Resolved {canonical_name} -> {jcode}",
        started,
        {"canonical_name": canonical_name, "jcode": jcode},
    )

    started = time.perf_counter()
    normalized = normalize_for_comparison(extracted)
    emit(
        "indication_normalization",
        "done",
        f"Mapped {len(normalized['covered_indications'])} indications",
        started,
        {
            "mapped": len(normalized["normalized_indications"]),
            "unmapped": normalized["unmapped_indications"],
        },
    )

    started = time.perf_counter()
    storage_info = store_policy_document_and_rule(
        payer_slug=payer_slug,
        policy_year=policy_year,
        pdf_filename=pdf_data["pdf_filename"],
        full_text=pdf_data["full_text"],
        filtered_text=filtered_text,
        content_hash=content_hash,
        extracted=extracted,
        normalized=normalized,
    )
    emit(
        "storage",
        "done",
        f"Stored rule {storage_info['rule_id']}",
        started,
        {"rule_id": storage_info["rule_id"]},
    )

    emit("history_extraction", "running", f"Extracting embedded history for {payer_name}")
    started = time.perf_counter()
    history_entries = extract_embedded_policy_history(
        pdf_data["full_text"],
        payer_name,
        drug=DEFAULT_DRUG,
        doc_format=doc_format,
    )
    store_history_entries(
        payer_id=storage_info["payer_id"],
        drug_id=storage_info["drug_id"],
        policy_document_id=storage_info["policy_document_id"],
        entries=history_entries,
    )
    severity_counts = Counter(entry["severity"] for entry in history_entries)
    emit(
        "history_extraction",
        "done",
        f"Extracted {len(history_entries)} history entries",
        started,
        {
            "changes_found": len(history_entries),
            "high_count": severity_counts.get("HIGH", 0),
            "medium_count": severity_counts.get("MEDIUM", 0),
            "low_count": severity_counts.get("LOW", 0),
        },
    )

    started = time.perf_counter()
    leaderboard = build_leaderboard(DEFAULT_DRUG)
    payer_score = next((entry for entry in leaderboard if entry["payer"] == payer_name), None)
    emit(
        "scoring",
        "done",
        f"Scored {payer_name}",
        started,
        {
            "overall_score": payer_score["overall_score"] if payer_score else None,
            "rank": payer_score["overall_rank"] if payer_score else None,
            "total_payers": payer_score["total_payers_ranked"] if payer_score else len(leaderboard),
        },
    )

    chunk_source = filtered_text if doc_format == "broad_oncology" else pdf_data["full_text"]
    chunks = chunk_text(chunk_source)
    store_chunks(storage_info["policy_document_id"], storage_info["payer_id"], storage_info["drug_id"], chunks)

    result_payload = {
        "payer": payer_name,
        "payer_slug": payer_slug,
        "drug": DEFAULT_DRUG,
        "policy_year": policy_year,
        "document_format": doc_format,
        "pdf_filename": pdf_data["pdf_filename"],
        "pdf_pages": pdf_data["total_pages"],
        "pdf_chars": pdf_data["char_count"],
        "filtered_chars": len(filtered_text),
        "rule_id": storage_info["rule_id"],
        "policy_document_id": storage_info["policy_document_id"],
        "canonical_name": canonical_name,
        "jcode": jcode,
        "extraction": extracted,
        "normalized": normalized,
        "history_entries": history_entries,
        "leaderboard_entry": payer_score,
        "top_difference": extract_top_difference(get_latest_rules(DEFAULT_DRUG)),
        "chunk_count": len(chunks),
        "stage_timings": timings,
    }
    results_path = save_result_json(payer_slug, policy_year, result_payload)
    emit(
        "complete",
        "done",
        f"{payer_name} {policy_year} ingested successfully",
        details={
            "rule_id": storage_info["rule_id"],
            "payer": payer_name,
            "drug": DEFAULT_DRUG,
            "year": policy_year,
            "chunks_stored": len(chunks),
            "results_file": str(results_path),
        },
    )
    return result_payload


def print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_init(_: argparse.Namespace) -> int:
    init_db()
    print(f"Initialized SQLite database at {DB_PATH}")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    def callback(event: dict[str, Any]) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        marker = ">"
        if event["status"] == "done":
            marker = "✓"
        elif event["status"] == "error":
            marker = "✗"
        elif event["status"] == "skipped":
            marker = "-"
        duration = event.get("duration_ms")
        duration_text = f"{duration}ms" if duration is not None else ""
        detail_fragments = []
        for key, value in (event.get("details") or {}).items():
            if value not in (None, [], {}):
                detail_fragments.append(f"{key}={value}")
        detail_text = " | " + ", ".join(detail_fragments) if detail_fragments else ""
        print(f"[{timestamp}] {marker} {event['stage']:<24} {duration_text:<8} {event['message']}{detail_text}")

    result = ingest_pdf(args.pdf, args.payer, args.year, progress_callback=callback)
    print_json(result)
    return 0


def cmd_score(args: argparse.Namespace) -> int:
    leaderboard = build_leaderboard(args.drug)
    print_json(leaderboard)
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    result = rag_query(args.question, drug=args.drug, payer=args.payer)
    print_json(result)
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    print_json(compare_rules(args.drug))
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    print_json(get_history(payer=args.payer, drug=args.drug))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PolicyRx pipeline")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Initialize SQLite database")
    init_parser.set_defaults(func=cmd_init)

    ingest_parser = subparsers.add_parser("ingest", help="Ingest a policy provider PDF")
    ingest_parser.add_argument("--pdf", required=True, help="Path to the PDF")
    ingest_parser.add_argument("--payer", required=True, choices=sorted(PAYER_REGISTRY))
    ingest_parser.add_argument("--year", type=int, default=DEFAULT_YEAR)
    ingest_parser.set_defaults(func=cmd_ingest)

    score_parser = subparsers.add_parser("score", help="Build policy provider leaderboard")
    score_parser.add_argument("--drug", default=DEFAULT_DRUG)
    score_parser.set_defaults(func=cmd_score)

    query_parser = subparsers.add_parser("query", help="Ask a RAG question")
    query_parser.add_argument("question")
    query_parser.add_argument("--drug", default=DEFAULT_DRUG)
    query_parser.add_argument("--payer")
    query_parser.set_defaults(func=cmd_query)

    compare_parser = subparsers.add_parser("compare", help="Return latest coverage rules")
    compare_parser.add_argument("--drug", default=DEFAULT_DRUG)
    compare_parser.set_defaults(func=cmd_compare)

    history_parser = subparsers.add_parser("history", help="Return embedded history entries")
    history_parser.add_argument("--drug", default=DEFAULT_DRUG)
    history_parser.add_argument("--payer")
    history_parser.set_defaults(func=cmd_history)
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        LOGGER.exception("Command failed: %s", exc)
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
