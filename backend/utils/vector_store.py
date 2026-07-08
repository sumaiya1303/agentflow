import hashlib
import os
import re
from pathlib import Path
from typing import Any, Optional
from utils.circuit_breaker import run_embedding_with_circuit

try:
    from langchain_ollama import OllamaEmbeddings
except ImportError:
    OllamaEmbeddings = None

try:
    import chromadb
    from chromadb.config import Settings
except ImportError:
    chromadb = None
    Settings = None


OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
CHROMA_PATH = os.getenv(
    "CHROMA_PATH",
    str(Path(__file__).resolve().parents[1] / "data" / "chroma"),
)
COLLECTION_NAME = "edgar_filing_summaries"
COMPANY_SUFFIXES = {
    "a",
    "co",
    "company",
    "corp",
    "corporation",
    "inc",
    "incorporated",
    "llc",
    "ltd",
    "plc",
    "the",
}

_client: Any = None
_collection: Any = None
_embedding_model: Optional[Any] = None


def normalize_company_name(company_name: str) -> str:
    """
    Convert a company name into a stable lookup key.

    This strips punctuation and common legal suffixes so repeated searches like
    "Apple" and "Apple Inc." can reuse the same local filing context.
    """
    words = re.findall(r"[a-z0-9]+", company_name.lower())
    meaningful_words = [word for word in words if word not in COMPANY_SUFFIXES]
    if not meaningful_words:
        meaningful_words = words
    return " ".join(meaningful_words).strip()


def compact_company_key(company_name: str) -> str:
    """
    Build a no-space company key for matching names with different spacing.

    This helps reuse cached filings for small input differences such as
    "JPMorgan Chase" versus "JP Morgan Chase" without asking SEC again.
    """
    return normalize_company_name(company_name).replace(" ", "")


def build_document_id(company_name: str, cik: Optional[str]) -> str:
    """
    Create a deterministic Chroma document id for a company filing summary.

    Chroma upserts need a stable id so the same cached filing is updated instead
    of duplicated when the user repeats a company search.
    """
    company_key = normalize_company_name(company_name)
    raw_id = f"{cik or 'no-cik'}:{company_key}"
    digest = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()
    return f"edgar-{digest}"


def get_chroma_collection() -> Optional[Any]:
    """
    Return the local Chroma collection used for EDGAR filing summaries.

    Chroma is chosen over Pinecone because it persists vectors on the local
    filesystem, needs no cloud index or API key, and preserves AgentFlow's
    zero-data-egress architecture for sensitive financial filing context.
    """
    global _client, _collection

    if chromadb is None or Settings is None:
        print("[VECTOR STORE] Chroma is not installed; falling back to live SEC fetches.")
        return None

    if _collection is not None:
        return _collection

    try:
        Path(CHROMA_PATH).mkdir(parents=True, exist_ok=True)
        # Chroma is used instead of Pinecone because it stores vectors locally,
        # needs no cloud index/API key, and preserves zero data egress.
        _client = chromadb.PersistentClient(
            path=CHROMA_PATH,
            settings=Settings(anonymized_telemetry=False),
        )
        _collection = _client.get_or_create_collection(name=COLLECTION_NAME)
        return _collection
    except Exception as e:
        print(f"[VECTOR STORE] Chroma initialization failed: {e}")
        return None


def get_embedding_model() -> Any:
    """
    Return the local Ollama embedding model used for Chroma vectors.

    The model is cached in memory so repeated retrievals do not recreate the
    client, and the base URL points at the existing local Ollama service.
    """
    global _embedding_model

    if OllamaEmbeddings is None:
        raise RuntimeError(
            "langchain-ollama is not installed, so local embeddings are unavailable."
        )

    if _embedding_model is None:
        _embedding_model = OllamaEmbeddings(
            model=OLLAMA_EMBED_MODEL,
            base_url=OLLAMA_HOST,
        )
    return _embedding_model


def embed_text(text: str) -> Optional[list[float]]:
    """
    Convert text into a local vector embedding through Ollama.

    Chroma needs numeric vectors for similarity search, and using Ollama keeps
    the embedding step local instead of sending SEC filing text to a cloud API.
    """
    def invoke_embedding_model() -> list[float]:
        """
        Call the local Ollama embedding model for one text string.

        The circuit breaker wraps this exact embedding operation so Chroma can
        skip vector work cleanly when local embeddings are unavailable.
        """
        return get_embedding_model().embed_query(text)

    return run_embedding_with_circuit(
        operation=invoke_embedding_model
    )


def first_document(result: dict) -> Optional[str]:
    """
    Extract the first stored document from a Chroma result.

    Chroma returns lists even for one requested item, so this small helper keeps
    cache reads simple and avoids repeated indexing checks.
    """
    documents = result.get("documents") or []
    if documents:
        return documents[0]
    return None


def get_document_by_metadata(collection: Any, where_filter: dict) -> Optional[str]:
    """
    Look up one cached filing summary by exact metadata.

    Exact metadata checks run before vector search so repeat queries can avoid
    both SEC network calls and unnecessary Ollama embedding work when possible.
    """
    try:
        result = collection.get(
            where=where_filter,
            limit=1,
            include=["documents"],
        )
        return first_document(result)
    except Exception as e:
        print(f"[VECTOR STORE] Metadata lookup failed: {e}")
        return None


def metadata_matches_company(metadata: dict, company_name: str, cik: Optional[str]) -> bool:
    """
    Decide whether a Chroma hit belongs to the requested company.

    Vector search can find nearby text, so this guard prevents the researcher
    from using a different company's filing summary as cached context.
    """
    if cik and metadata.get("cik") == cik:
        return True

    company_key = normalize_company_name(company_name)
    compact_key = compact_company_key(company_name)
    return (
        metadata.get("company_key") == company_key
        or metadata.get("compact_company_key") == compact_key
    )


def query_similar_filing_summary(
    collection: Any,
    company_name: str,
    cik: Optional[str],
) -> Optional[str]:
    """
    Search Chroma for a semantically relevant prior filing summary.

    This gives the researcher agent a local retrieval path for repeated or
    slightly varied company queries while still validating the company metadata.
    """
    try:
        if collection.count() == 0:
            return None

        query_text = f"SEC EDGAR filing summary for {company_name}"
        query_embedding = embed_text(query_text)
        if query_embedding is None:
            print("[VECTOR STORE] Embedding unavailable; skipping vector lookup.")
            return None

        result = collection.query(
            query_embeddings=[query_embedding],
            n_results=3,
            include=["documents", "metadatas"],
        )
    except Exception as e:
        print(f"[VECTOR STORE] Vector lookup failed: {e}")
        return None

    documents = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]

    for document, metadata in zip(documents, metadatas):
        if metadata_matches_company(metadata or {}, company_name, cik):
            return document
    return None


def get_cached_filing_summary(company_name: str, cik: Optional[str] = None) -> Optional[str]:
    """
    Retrieve a cached EDGAR filing summary from the local vector store.

    The cache is checked before live SEC fetches so repeat queries can reuse
    prior filing context and keep the pipeline faster and more private.
    """
    collection = get_chroma_collection()
    if collection is None:
        return None

    company_key = normalize_company_name(company_name)
    compact_key = compact_company_key(company_name)

    for where_filter in (
        {"company_key": company_key},
        {"compact_company_key": compact_key},
    ):
        document = get_document_by_metadata(collection, where_filter)
        if document:
            print("[VECTOR STORE] Reusing cached EDGAR summary by company name.")
            return document

    if cik:
        document = get_document_by_metadata(collection, {"cik": cik})
        if document:
            print("[VECTOR STORE] Reusing cached EDGAR summary by CIK.")
            return document

    document = query_similar_filing_summary(collection, company_name, cik)
    if document:
        print("[VECTOR STORE] Reusing cached EDGAR summary by vector search.")
        return document

    return None


def should_store_filing_summary(summary_text: str) -> bool:
    """
    Decide whether a summary is real filing context worth caching.

    The vector store should contain SEC-derived summaries, not error messages or
    private-company notices that could become stale or misleading.
    """
    return summary_text.startswith("=== REAL FINANCIAL DATA FROM SEC EDGAR FILINGS ===")


def store_filing_summary(company_name: str, cik: Optional[str], summary_text: str) -> None:
    """
    Embed and persist an EDGAR filing summary in local Chroma.

    Saving the summary after a successful SEC fetch lets future researcher runs
    retrieve the same local context instead of re-fetching the filing facts.
    """
    if not should_store_filing_summary(summary_text):
        return

    collection = get_chroma_collection()
    if collection is None:
        return

    try:
        summary_embedding = embed_text(summary_text)
        if summary_embedding is None:
            print("[VECTOR STORE] Embedding unavailable; skipping Chroma store.")
            return

        collection.upsert(
            ids=[build_document_id(company_name, cik)],
            embeddings=[summary_embedding],
            documents=[summary_text],
            metadatas=[
                {
                    "company_name": company_name,
                    "company_key": normalize_company_name(company_name),
                    "compact_company_key": compact_company_key(company_name),
                    "cik": cik or "",
                    "source": "sec_edgar",
                }
            ],
        )
        print("[VECTOR STORE] Stored EDGAR summary in local Chroma.")
    except Exception as e:
        print(f"[VECTOR STORE] Failed to store EDGAR summary: {e}")
