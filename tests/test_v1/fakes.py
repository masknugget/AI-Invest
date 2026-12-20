"""
轻量内存 MongoDB / Redis 测试替身（仅实现 /api/v1 服务层用到的方法，零第三方依赖）
"""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from bson import ObjectId


def _get_value(doc: Dict[str, Any], key: str) -> Any:
    current: Any = doc
    for part in key.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _match(doc: Dict[str, Any], query: Optional[Dict[str, Any]]) -> bool:
    if not query:
        return True
    for key, cond in query.items():
        if key == "$or":
            if not any(_match(doc, sub) for sub in cond):
                return False
            continue
        value = _get_value(doc, key)
        if isinstance(cond, dict):
            for op, operand in cond.items():
                if op == "$in":
                    if isinstance(value, list):
                        if not any(v in operand for v in value):
                            return False
                    elif value not in operand:
                        return False
                elif op == "$ne":
                    if value == operand:
                        return False
                elif op == "$gt":
                    if value is None or value <= operand:
                        return False
                elif op == "$gte":
                    if value is None or value < operand:
                        return False
                elif op == "$lte":
                    if value is None or value > operand:
                        return False
                elif op == "$exists":
                    if (value is not None) != bool(operand):
                        return False
                else:
                    raise NotImplementedError(f"FakeMongo 暂不支持操作符 {op}")
        elif value != cond:
            return False
    return True


def _project(doc: Dict[str, Any], projection: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not projection:
        return copy.deepcopy(doc)
    include_keys = {k for k, v in projection.items() if v and k != "_id"}
    if include_keys:
        result = {k: copy.deepcopy(doc[k]) for k in include_keys if k in doc}
        # 与真实 MongoDB 一致：包含式投影默认保留 _id，除非显式 _id: 0
        if projection.get("_id") not in (0, False) and "_id" in doc:
            result["_id"] = copy.deepcopy(doc["_id"])
    else:
        result = copy.deepcopy(doc)
    if projection.get("_id") is False or projection.get("_id") == 0:
        result.pop("_id", None)
    return result


class FakeCursor:
    def __init__(self, docs: List[Dict[str, Any]]):
        self._docs = docs
        self._skip = 0
        self._limit: Optional[int] = None

    def sort(self, key_or_list: Any, direction: int = 1) -> "FakeCursor":
        keys = key_or_list if isinstance(key_or_list, list) else [(key_or_list, direction)]
        for key, direc in reversed(keys):
            self._docs.sort(key=lambda d: (_get_value(d, key) is None, _get_value(d, key)), reverse=(direc < 0))
        return self

    def skip(self, count: int) -> "FakeCursor":
        self._skip = max(0, int(count))
        return self

    def limit(self, count: int) -> "FakeCursor":
        self._limit = int(count) if count else None
        return self

    def _window(self) -> List[Dict[str, Any]]:
        docs = self._docs[self._skip :]
        if self._limit is not None:
            docs = docs[: self._limit]
        return docs

    async def to_list(self, length: Optional[int] = None) -> List[Dict[str, Any]]:
        docs = self._window()
        return docs[:length] if length is not None else list(docs)

    def __aiter__(self):
        self._iter = iter(self._window())
        return self

    async def __anext__(self):
        try:
            return next(self._iter)
        except StopIteration as exc:
            raise StopAsyncIteration from exc


class FakeCollection:
    def __init__(self, name: str):
        self.name = name
        self.docs: List[Dict[str, Any]] = []

    async def create_index(self, *args: Any, **kwargs: Any) -> str:
        return "fake_index"

    def find(self, query: Optional[Dict[str, Any]] = None, projection: Optional[Dict[str, Any]] = None) -> FakeCursor:
        matched = [_project(doc, projection) for doc in self.docs if _match(doc, query)]
        return FakeCursor(matched)

    async def find_one(
        self,
        query: Optional[Dict[str, Any]] = None,
        projection: Optional[Dict[str, Any]] = None,
        sort: Optional[List[tuple]] = None,
    ) -> Optional[Dict[str, Any]]:
        matched = [doc for doc in self.docs if _match(doc, query)]
        if sort:
            for key, direc in reversed(sort):
                matched.sort(key=lambda d: (_get_value(d, key) is None, _get_value(d, key)), reverse=(direc < 0))
        return _project(matched[0], projection) if matched else None

    async def insert_one(self, doc: Dict[str, Any]) -> SimpleNamespace:
        stored = copy.deepcopy(doc)
        if "_id" not in stored:
            stored["_id"] = ObjectId()
        self.docs.append(stored)
        return SimpleNamespace(inserted_id=stored["_id"])

    def _apply_update(self, doc: Dict[str, Any], update: Dict[str, Any], is_insert: bool = False) -> None:
        for field, value in (update.get("$set") or {}).items():
            doc[field] = copy.deepcopy(value)
        if is_insert:
            for field, value in (update.get("$setOnInsert") or {}).items():
                doc[field] = copy.deepcopy(value)
        for field, value in (update.get("$inc") or {}).items():
            doc[field] = doc.get(field, 0) + value
        for field, value in (update.get("$push") or {}).items():
            bucket = doc.setdefault(field, [])
            if isinstance(value, dict) and "$each" in value:
                bucket.extend(copy.deepcopy(value["$each"]))
            else:
                bucket.append(copy.deepcopy(value))
        for field, value in (update.get("$addToSet") or {}).items():
            bucket = doc.setdefault(field, [])
            if value not in bucket:
                bucket.append(copy.deepcopy(value))
        for field, cond in (update.get("$pull") or {}).items():
            bucket = doc.get(field)
            if isinstance(bucket, list):
                doc[field] = [item for item in bucket if not _match(item if isinstance(item, dict) else {"_v": item}, cond if isinstance(cond, dict) else {"_v": cond})]

    async def update_one(self, query: Dict[str, Any], update: Dict[str, Any], upsert: bool = False) -> SimpleNamespace:
        for doc in self.docs:
            if _match(doc, query):
                self._apply_update(doc, update)
                return SimpleNamespace(matched_count=1, modified_count=1, upserted_id=None)
        if upsert:
            new_doc = {k: v for k, v in query.items() if not k.startswith("$") and not isinstance(v, dict)}
            self._apply_update(new_doc, update, is_insert=True)
            if "_id" not in new_doc:
                new_doc["_id"] = ObjectId()
            self.docs.append(new_doc)
            return SimpleNamespace(matched_count=0, modified_count=0, upserted_id=new_doc["_id"])
        return SimpleNamespace(matched_count=0, modified_count=0, upserted_id=None)

    async def update_many(self, query: Dict[str, Any], update: Dict[str, Any]) -> SimpleNamespace:
        count = 0
        for doc in self.docs:
            if _match(doc, query):
                self._apply_update(doc, update)
                count += 1
        return SimpleNamespace(matched_count=count, modified_count=count)

    async def delete_one(self, query: Dict[str, Any]) -> SimpleNamespace:
        for idx, doc in enumerate(self.docs):
            if _match(doc, query):
                self.docs.pop(idx)
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)

    async def delete_many(self, query: Dict[str, Any]) -> SimpleNamespace:
        before = len(self.docs)
        self.docs = [doc for doc in self.docs if not _match(doc, query)]
        return SimpleNamespace(deleted_count=before - len(self.docs))

    async def count_documents(self, query: Optional[Dict[str, Any]] = None) -> int:
        return sum(1 for doc in self.docs if _match(doc, query))

    async def distinct(self, key: str, query: Optional[Dict[str, Any]] = None) -> List[Any]:
        seen: List[Any] = []
        for doc in self.docs:
            if _match(doc, query):
                val = _get_value(doc, key)
                if val is not None and val not in seen:
                    seen.append(val)
        return seen

    async def estimated_document_count(self) -> int:
        return len(self.docs)

    def aggregate(self, pipeline: List[Dict[str, Any]]) -> FakeCursor:
        docs = list(self.docs)
        group_spec = None
        for stage in pipeline:
            if "$match" in stage:
                docs = [d for d in docs if _match(d, stage["$match"])]
            elif "$group" in stage:
                group_spec = stage["$group"]
        if group_spec:
            row: Dict[str, Any] = {"_id": None}
            for field, expr in group_spec.items():
                if field == "_id":
                    continue
                source_field = expr["$max"] if "$max" in expr else expr.get("$min")
                source_field = source_field.lstrip("$")
                values = [_get_value(d, source_field) for d in docs if _get_value(d, source_field) is not None]
                if values:
                    row[field] = max(values) if "$max" in expr else min(values)
            return FakeCursor([row] if len(row) > 1 else [])
        return FakeCursor(docs)


class FakeDatabase:
    def __init__(self):
        self._collections: Dict[str, FakeCollection] = {}

    def __getitem__(self, name: str) -> FakeCollection:
        if name not in self._collections:
            self._collections[name] = FakeCollection(name)
        return self._collections[name]

    async def list_collection_names(self) -> List[str]:
        return list(self._collections.keys())


class FakePipeline:
    def __init__(self, redis: "FakeRedis"):
        self.redis = redis
        self.ops: List[tuple] = []

    def hincrby(self, key: str, field: str, amount: int = 1) -> None:
        self.ops.append(("hincrby", key, field, amount))

    def hincrbyfloat(self, key: str, field: str, amount: float = 1.0) -> None:
        self.ops.append(("hincrbyfloat", key, field, amount))

    def expire(self, key: str, seconds: int) -> None:
        self.ops.append(("expire", key, seconds))

    async def execute(self) -> List[Any]:
        for op in self.ops:
            if op[0] in {"hincrby", "hincrbyfloat"}:
                bucket = self.redis.hashes.setdefault(op[1], {})
                bucket[op[2]] = bucket.get(op[2], 0) + op[3]
        return []


class FakeRedis:
    def __init__(self):
        self.hashes: Dict[str, Dict[str, Any]] = {}
        self.sets: Dict[str, set] = {}
        self.strings: Dict[str, Any] = {}
        self.lists: Dict[str, List[Any]] = {}
        self.zsets: Dict[str, Dict[str, float]] = {}
        self.expirations: Dict[str, float] = {}

    async def hgetall(self, key: str) -> Dict[str, Any]:
        return dict(self.hashes.get(key, {}))

    async def sadd(self, key: str, *values: Any) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(values)
        return len(bucket) - before

    async def srem(self, key: str, *values: Any) -> int:
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.difference_update(values)
        return before - len(bucket)

    async def sismember(self, key: str, value: Any) -> bool:
        return value in self.sets.get(key, set())

    async def scard(self, key: str) -> int:
        return len(self.sets.get(key, set()))

    async def expire(self, key: str, seconds: int) -> bool:
        self.expirations[key] = seconds
        return True

    async def pexpire(self, key: str, ms: int) -> bool:
        self.expirations[key] = ms / 1000.0
        return True

    async def get(self, key: str) -> Any:
        return self.strings.get(key)

    async def set(self, key: str, value: Any, ex: Optional[int] = None, px: Optional[int] = None, nx: bool = False, xx: bool = False) -> Any:
        if nx and key in self.strings:
            return None
        if xx and key not in self.strings:
            return None
        self.strings[key] = str(value)
        if ex is not None:
            self.expirations[key] = float(ex)
        elif px is not None:
            self.expirations[key] = float(px) / 1000.0
        return True

    async def setex(self, key: str, seconds: int, value: Any) -> bool:
        self.strings[key] = str(value)
        self.expirations[key] = float(seconds)
        return True

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            for store in (self.strings, self.hashes, self.sets, self.lists, self.zsets):
                if key in store:
                    del store[key]
                    removed += 1
            self.expirations.pop(key, None)
        return removed

    async def lpush(self, key: str, *values: Any) -> int:
        lst = self.lists.setdefault(key, [])
        for v in values:
            lst.insert(0, str(v))
        return len(lst)

    async def rpoplpush(self, source: str, destination: str) -> Optional[str]:
        src = self.lists.get(source, [])
        if not src:
            return None
        val = src.pop()
        self.lists.setdefault(destination, []).insert(0, val)
        return val

    async def lrem(self, key: str, count: int, value: Any) -> int:
        lst = self.lists.get(key, [])
        target = str(value)
        removed = 0
        new_lst = []
        for item in lst:
            if item == target and (count == 0 or removed < abs(count)):
                removed += 1
            else:
                new_lst.append(item)
        self.lists[key] = new_lst
        return removed

    async def lrange(self, key: str, start: int, end: int) -> List[str]:
        lst = self.lists.get(key, [])
        if end == -1:
            return list(lst[start:])
        return list(lst[start : end + 1])

    async def zadd(self, key: str, mapping: Dict[str, float]) -> int:
        z = self.zsets.setdefault(key, {})
        added = 0
        for member, score in mapping.items():
            if member not in z:
                added += 1
            z[str(member)] = float(score)
        return added

    async def zrangebyscore(self, key: str, min_score: float, max_score: float, start: int = 0, num: Optional[int] = None) -> List[str]:
        z = self.zsets.get(key, {})
        members = [m for m, s in sorted(z.items(), key=lambda kv: kv[1]) if float(min_score) <= s <= float(max_score)]
        if num is not None:
            return members[start : start + num]
        return members[start:]

    async def zrem(self, key: str, *members: str) -> int:
        z = self.zsets.get(key, {})
        removed = 0
        for m in members:
            if m in z:
                del z[m]
                removed += 1
        return removed

    async def scan_iter(self, match: Optional[str] = None):
        import fnmatch

        all_keys = set(self.strings) | set(self.hashes) | set(self.sets) | set(self.lists) | set(self.zsets)
        pattern = match or "*"
        for k in sorted(all_keys):
            if fnmatch.fnmatch(k, pattern):
                yield k

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)
