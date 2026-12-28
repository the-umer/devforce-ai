"""Project knowledge: PostgreSQL holds the text, Qdrant holds a searchable copy.

Every read and write is scoped by owner and project. Qdrant can be lost and rebuilt.
"""

from __future__ import annotations

import uuid
from functools import lru_cache
from typing import Any

from qdrant_client import QdrantClient, models
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.config import get_settings
from database.models import ProjectMemory
from database.models.base import utcnow
from memory.retrieval.embeddings import SIZE, get_embedder
from monitoring.logging import get_logger
from monitoring.redaction import redact

log = get_logger("memory")
COLLECTION = "project_memory"


@lru_cache
def _qdrant() -> QdrantClient | None:
    url = get_settings().qdrant_url
    if not url:
        return None
    try:
        client = QdrantClient(url=url, timeout=10, check_compatibility=False)
        if not client.collection_exists(COLLECTION):
            client.create_collection(
                COLLECTION, models.VectorParams(size=SIZE, distance=models.Distance.COSINE)
            )
            for field in ("owner_id", "project_id"):
                client.create_payload_index(COLLECTION, field, models.PayloadSchemaType.KEYWORD)
        return client
    except Exception as error:
        log.warning("qdrant_unavailable", error=str(error)[:300])
        return None


def remember(
    session: Session,
    owner_id: uuid.UUID,
    project_id: uuid.UUID,
    kind: str,
    key: str,
    content: str,
    source: str = "",
) -> None:
    """Save or replace one piece of project knowledge. Anything that looks like a credential is removed first."""
    content = redact(content)[:20_000]
    memory_id = uuid.uuid4()
    statement = insert(ProjectMemory).values(
        id=memory_id,
        owner_id=owner_id,
        project_id=project_id,
        kind=kind,
        key=key[:300],
        content=content,
        source=source[:300],
    )
    saved = session.execute(
        statement.on_conflict_do_update(
            index_elements=["project_id", "kind", "key"],
            set_={"content": content, "source": source[:300], "updated_at": utcnow()},
        ).returning(ProjectMemory.id)
    ).scalar_one()
    _index([(saved, owner_id, project_id, f"{key}\n{content}"[:4000])])


def _index(rows: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID, str]]) -> None:
    client = _qdrant()
    embedder = get_embedder() if client else None
    if not client or not embedder or not rows:
        return
    try:
        vectors = embedder.embed([row[3] for row in rows])
        client.upsert(
            COLLECTION,
            [
                models.PointStruct(
                    id=str(row[0]),
                    vector=vector,
                    payload={"owner_id": str(row[1]), "project_id": str(row[2])},
                )
                for row, vector in zip(rows, vectors, strict=True)
            ],
        )
    except Exception as error:
        log.warning("memory_index_failed", error=str(error)[:300])


def reindex(session: Session) -> int:
    """Rebuild the search copy from PostgreSQL."""
    rows = session.scalars(select(ProjectMemory)).all()
    for start in range(0, len(rows), 64):
        chunk = rows[start : start + 64]
        _index([(r.id, r.owner_id, r.project_id, f"{r.key}\n{r.content}"[:4000]) for r in chunk])
    return len(rows)


def search(
    session: Session, owner_id: uuid.UUID, project_id: uuid.UUID, query: str, limit: int = 8
) -> list[ProjectMemory]:
    scope = (ProjectMemory.owner_id == owner_id, ProjectMemory.project_id == project_id)
    client = _qdrant()
    embedder = get_embedder() if client else None
    if client and embedder:
        try:
            must: list[Any] = [
                models.FieldCondition(key="owner_id", match=models.MatchValue(value=str(owner_id))),
                models.FieldCondition(key="project_id", match=models.MatchValue(value=str(project_id))),
            ]
            found = client.query_points(
                COLLECTION,
                query=embedder.embed([query])[0],
                query_filter=models.Filter(must=must),
                limit=limit,
            )
            order = {uuid.UUID(str(p.id)): i for i, p in enumerate(found.points)}
            # PostgreSQL applies the scope again: the vector store is never the authority on access.
            rows = session.scalars(select(ProjectMemory).where(*scope, ProjectMemory.id.in_(order))).all()
            return sorted(rows, key=lambda r: order[r.id])
        except Exception as error:
            log.warning("memory_search_failed", error=str(error)[:300])
    document = func.to_tsvector("english", ProjectMemory.key + " " + ProjectMemory.content)
    terms = func.to_tsquery("english", " | ".join(w for w in _words(query)) or "''")
    return list(
        session.scalars(
            select(ProjectMemory)
            .where(*scope, document.op("@@")(terms))
            .order_by(func.ts_rank(document, terms).desc())
            .limit(limit)
        )
    )


def _words(query: str) -> list[str]:
    return [
        "".join(c for c in word if c.isalnum()) for word in query.split() if any(c.isalnum() for c in word)
    ][:20]
