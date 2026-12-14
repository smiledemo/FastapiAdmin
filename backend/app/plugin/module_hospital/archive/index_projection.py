"""Optional Milvus projection of stable chunk IDs and keyed lexical vectors."""

from collections import Counter
from functools import cached_property
from hashlib import blake2b, sha256
from math import sqrt
from os import getenv

from app.config.setting import settings

COLLECTION = "hospital_archive_chunks_v1"


def projection_enabled():
    name = settings.HOSPITAL_ARCHIVE_MILVUS_DB
    return bool(settings.HOSPITAL_ARCHIVE_MILVUS_URI and name and name not in {"default", getenv("MILVUS_DB") or "yuxi"})


def lexical_vector(text, tenant_id):
    # The secondary index receives weighted opaque token IDs. The original text stays in PostgreSQL.
    tokens = Counter()
    previous = None
    for char in text:
        if char.isspace():
            previous = None
            continue
        tokens[char] += 1
        if previous is not None:
            tokens[previous + char] += 1
        previous = char
    key = sha256(f"{settings.SECRET_KEY}:hospital-index:{tenant_id}".encode()).digest()
    vector = {}
    for term, count in tokens.items():
        feature = int.from_bytes(blake2b(term.encode(), key=key, digest_size=4).digest(), "big") & 0x7FFFFFFF
        vector[feature] = vector.get(feature, 0) + count
    length = sqrt(sum(weight * weight for weight in vector.values()))
    return {feature: weight / length for feature, weight in vector.items()} if length else {0: 1.0}


class MilvusArchiveProjection:
    @cached_property
    def client(self):
        from pymilvus import MilvusClient

        return MilvusClient(
            uri=settings.HOSPITAL_ARCHIVE_MILVUS_URI,
            token=settings.HOSPITAL_ARCHIVE_MILVUS_TOKEN,
            db_name=settings.HOSPITAL_ARCHIVE_MILVUS_DB,
            timeout=5,
        )

    def ensure_collection(self):
        if self.client.has_collection(COLLECTION, timeout=5):
            return
        from pymilvus import DataType

        schema = self.client.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field("chunk_key", DataType.VARCHAR, is_primary=True, max_length=40)
        schema.add_field("tenant_id", DataType.INT64, is_partition_key=True)
        schema.add_field("version_id", DataType.INT64)
        schema.add_field("approval_id", DataType.INT64)
        schema.add_field("keyword_vector", DataType.SPARSE_FLOAT_VECTOR)
        indexes = self.client.prepare_index_params()
        indexes.add_index(field_name="keyword_vector", index_type="SPARSE_INVERTED_INDEX", metric_type="IP")
        self.client.create_collection(COLLECTION, schema=schema, index_params=indexes, consistency_level="Strong", timeout=15)

    def remove(self, tenant_id, version_id):
        if self.client.has_collection(COLLECTION, timeout=5):
            self.client.delete(COLLECTION, filter=f"tenant_id == {int(tenant_id)} and version_id == {int(version_id)}", timeout=8)

    def upsert(self, tenant_id, version_id, approval_id, rows):
        self.ensure_collection()
        data = [{"chunk_key": key, "tenant_id": tenant_id, "version_id": version_id, "approval_id": approval_id, "keyword_vector": lexical_vector(text, tenant_id)} for key, text in rows]
        self.client.upsert(COLLECTION, data=data, timeout=8)

    def close(self):
        if "client" in self.__dict__:
            self.client.close()
