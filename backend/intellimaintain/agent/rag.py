"""Retrieval-Augmented Generation knowledge store.

Indexed sources
  * engineering knowledge base (backend/knowledge_base/*.md)
  * machine profiles (nameplate data, notes)
  * maintenance history / work orders
  * alert incident reports (AI summaries and resolutions)
  * notable security incidents
Live predictions are *not* embedded (they change every few seconds); the agent reads them
through tools and a live fleet snapshot injected into its prompt.

Embeddings: sentence-transformers `BAAI/bge-small-en-v1.5` running locally (no API key).
Vector store: Chroma (persistent). A hashing-vectoriser + in-memory store is used as a
fallback if either dependency is unavailable.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

import numpy as np
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter
from sqlalchemy import select

from intellimaintain.common.config import Settings
from intellimaintain.db.database import session_scope
from intellimaintain.db.models import Alert, Machine, MaintenanceLog

log = logging.getLogger("agent.rag")


class HashingEmbeddings(Embeddings):
    """Dependency-free fallback embeddings (bag of hashed word n-grams)."""

    def __init__(self, dim: int = 1024):
        from sklearn.feature_extraction.text import HashingVectorizer

        self.v = HashingVectorizer(n_features=dim, ngram_range=(1, 2), alternate_sign=False, norm="l2",
                                   stop_words="english")

    def embed_documents(self, texts):
        return self.v.transform(texts).toarray().astype(np.float32).tolist()

    def embed_query(self, text):
        return self.embed_documents([text])[0]


class KnowledgeStore:
    def __init__(self, settings: Settings):
        self.s = settings
        self.store = None
        self.embedding_name = ""
        self.backend = ""
        self.ready = threading.Event()
        self.doc_count = 0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ setup
    def initialise(self) -> None:
        try:
            emb = self._embeddings()
            self.store = self._vector_store(emb)
            self.rebuild()
        except Exception:
            log.exception("knowledge store initialisation failed")
        finally:
            self.ready.set()

    def _embeddings(self) -> Embeddings:
        cache = Path.home() / ".cache" / "huggingface" / "hub" / f"models--{self.s.embedding_model.replace('/', '--')}"
        if cache.exists():
            os.environ.setdefault("HF_HUB_OFFLINE", "1")   # model cached: skip network checks
        try:
            from langchain_huggingface import HuggingFaceEmbeddings

            emb = HuggingFaceEmbeddings(model_name=self.s.embedding_model, encode_kwargs={"normalize_embeddings": True})
            emb.embed_query("warm-up")
            self.embedding_name = self.s.embedding_model
            return emb
        except Exception as exc:
            log.warning("sentence-transformers embeddings unavailable (%s) - using hashing embeddings", exc)
            self.embedding_name = "hashing-vectorizer (fallback)"
            return HashingEmbeddings()

    def _vector_store(self, emb: Embeddings):
        suffix = "hash" if isinstance(emb, HashingEmbeddings) else "st"
        try:
            from langchain_chroma import Chroma

            path = self.s.data_dir / f"vectorstore_{suffix}"
            store = Chroma(collection_name="intellimaintain", embedding_function=emb, persist_directory=str(path),
                           collection_metadata={"hnsw:space": "cosine"})
            self.backend = "chroma"
            return store
        except Exception as exc:
            from langchain_core.vectorstores import InMemoryVectorStore

            log.warning("Chroma unavailable (%s) - using in-memory vector store", exc)
            self.backend = "in-memory"
            return InMemoryVectorStore(emb)

    # ------------------------------------------------------------------ indexing
    def _upsert(self, docs: list[Document], ids: list[str]) -> None:
        if not docs or self.store is None:
            return
        with self._lock:
            try:
                self.store.delete(ids=ids)
            except Exception:
                pass
            self.store.add_documents(docs, ids=ids)

    def rebuild(self) -> None:
        docs, ids = [], []
        header_split = MarkdownHeaderTextSplitter([("#", "title"), ("##", "section")], strip_headers=False)
        char_split = RecursiveCharacterTextSplitter(chunk_size=1100, chunk_overlap=120)
        for path in sorted(self.s.knowledge_base_dir.glob("*.md")):
            chunks = char_split.split_documents(header_split.split_text(path.read_text(encoding="utf-8")))
            for i, chunk in enumerate(chunks):
                chunk.metadata.update(source=path.name, doc_type="manual", machine_id="")
                docs.append(chunk)
                ids.append(f"kb:{path.stem}:{i}")
        with session_scope() as db:
            for m in db.scalars(select(Machine)).all():
                docs.append(self._machine_doc(m))
                ids.append(f"machine:{m.id}")
            for log_ in db.scalars(select(MaintenanceLog)).all():
                docs.append(self._maintenance_doc(log_))
                ids.append(f"maintenance:{log_.id}")
            for a in db.scalars(select(Alert).where((Alert.ai_summary != "") | (Alert.resolution_note != ""))).all():
                docs.append(self._alert_doc(a))
                ids.append(f"alert:{a.id}")
        self._upsert(docs, ids)
        self.doc_count = len(docs)
        log.info("knowledge base indexed: %d chunks (%s, %s)", len(docs), self.backend, self.embedding_name)

    @staticmethod
    def _machine_doc(m: Machine) -> Document:
        text = (f"Machine profile {m.id} - {m.name}. Type: {m.machine_type.replace('_', ' ')}. Location: {m.location}. "
                f"Criticality class {m.criticality}. Manufacturer {m.manufacturer} model {m.model_number}. "
                f"Rated {m.rated_power_kw} kW, {m.rated_current_a} A, {m.rated_rpm:.0f} rpm, {m.rated_voltage_v:.0f} V. "
                f"ISO 10816 class {m.iso_class}. Temperature limits: warning {m.temp_warning_c} °C, critical "
                f"{m.temp_critical_c} °C. Installed {m.installed_on}. Notes: {m.notes}")
        return Document(page_content=text, metadata={"source": f"machine:{m.id}", "doc_type": "machine", "machine_id": m.id})

    @staticmethod
    def _maintenance_doc(l: MaintenanceLog) -> Document:
        text = (f"Maintenance record for {l.machine_id} on {l.created_at:%Y-%m-%d}: [{l.kind}] {l.title}. "
                f"{l.description} Parts: {l.parts_used or 'none'}. Downtime {l.downtime_hours} h. "
                f"Status {l.status}, priority {l.priority}." + (f" Confirmed fault: {l.fault_type}." if l.fault_type else ""))
        return Document(page_content=text, metadata={"source": f"maintenance:{l.id}", "doc_type": "maintenance",
                                                     "machine_id": l.machine_id})

    @staticmethod
    def _alert_doc(a: Alert) -> Document:
        text = (f"Incident on {a.created_at:%Y-%m-%d %H:%M} for {a.machine_id or a.device_id}: {a.title}. {a.message} "
                f"Status {a.status}. Resolution: {a.resolution_note or 'n/a'}. Analysis: {a.ai_summary or 'n/a'}")
        return Document(page_content=text, metadata={"source": f"alert:{a.id}", "doc_type": "incident",
                                                     "machine_id": a.machine_id or ""})

    def index_maintenance(self, log_: MaintenanceLog) -> None:
        self._upsert([self._maintenance_doc(log_)], [f"maintenance:{log_.id}"])

    def index_alert(self, alert: Alert) -> None:
        self._upsert([self._alert_doc(alert)], [f"alert:{alert.id}"])

    # ------------------------------------------------------------------ retrieval
    def search(self, query: str, k: int | None = None, machine_id: str | None = None) -> list[Document]:
        if not self.ready.wait(timeout=30) or self.store is None:
            return []
        k = k or self.s.rag_top_k
        try:
            if machine_id and self.backend == "chroma":
                scoped = self.store.similarity_search(query, k=k, filter={"machine_id": {"$in": [machine_id, ""]}})
                return scoped
            return self.store.similarity_search(query, k=k)
        except Exception as exc:
            log.warning("retrieval failed: %s", exc)
            return []
