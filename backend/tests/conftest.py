from copy import deepcopy
from types import SimpleNamespace

import pytest
from bson import ObjectId
from httpx import ASGITransport, AsyncClient
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.config import Settings
from app.main import create_app


def _matches(doc: dict, filt: dict) -> bool:
    for key, expected in filt.items():
        actual = doc.get(key)
        if isinstance(expected, dict):
            for op, val in expected.items():
                if op == "$lt" and not (actual is not None and actual < val):
                    return False
                if op == "$gt" and not (actual is not None and actual > val):
                    return False
                if op == "$lte" and not (actual is not None and actual <= val):
                    return False
                if op == "$gte" and not (actual is not None and actual >= val):
                    return False
        else:
            if actual != expected:
                return False
    return True


class FakeCollection:
    """Minimal async MongoDB collection double supporting unique indexes and atomic updates."""

    def __init__(self):
        self.docs: list[dict] = []
        self.indexes: list[dict] = []

    async def create_index(self, keys, **kwargs):
        self.indexes.append({"keys": keys, **kwargs})
        return str(keys)

    def _check_unique(self, doc: dict, exclude_idx: int | None = None) -> None:
        for idx_spec in self.indexes:
            if not idx_spec.get("unique"):
                continue
            key = idx_spec["keys"]
            if not isinstance(key, str):
                continue
            val = doc.get(key)
            for i, existing in enumerate(self.docs):
                if i == exclude_idx:
                    continue
                if existing.get(key) == val:
                    raise DuplicateKeyError(f"Duplicate key on {key}")

    async def find_one(self, filt: dict):
        for doc in self.docs:
            if _matches(doc, filt):
                return deepcopy(doc)
        return None

    async def insert_one(self, doc: dict):
        new_doc = deepcopy(doc)
        new_doc.setdefault("_id", ObjectId())
        self._check_unique(new_doc)
        self.docs.append(new_doc)
        return SimpleNamespace(inserted_id=new_doc["_id"])

    async def update_one(self, filt: dict, update: dict, upsert: bool = False):
        for i, doc in enumerate(self.docs):
            if _matches(doc, filt):
                updated = deepcopy(doc)
                if "$set" in update:
                    updated.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, v in update["$inc"].items():
                        updated[k] = updated.get(k, 0) + v
                self._check_unique(updated, exclude_idx=i)
                self.docs[i] = updated
                return SimpleNamespace(matched_count=1, modified_count=1)
        if upsert:
            new_doc = deepcopy({k: v for k, v in filt.items() if not isinstance(v, dict)})
            new_doc.setdefault("_id", ObjectId())
            if "$set" in update:
                new_doc.update(deepcopy(update["$set"]))
            if "$inc" in update:
                for k, v in update["$inc"].items():
                    new_doc[k] = new_doc.get(k, 0) + v
            self._check_unique(new_doc)
            self.docs.append(new_doc)
            return SimpleNamespace(matched_count=0, modified_count=0, upserted_id=new_doc["_id"])
        return SimpleNamespace(matched_count=0, modified_count=0)

    async def find_one_and_update(
        self,
        filt: dict,
        update: dict,
        return_document=ReturnDocument.BEFORE,
    ):
        for i, doc in enumerate(self.docs):
            if _matches(doc, filt):
                before = deepcopy(doc)
                updated = deepcopy(doc)
                if "$set" in update:
                    updated.update(deepcopy(update["$set"]))
                if "$inc" in update:
                    for k, v in update["$inc"].items():
                        updated[k] = updated.get(k, 0) + v
                self._check_unique(updated, exclude_idx=i)
                self.docs[i] = updated
                return deepcopy(updated if return_document == ReturnDocument.AFTER else before)
        return None

    async def delete_one(self, filt: dict):
        for i, doc in enumerate(self.docs):
            if _matches(doc, filt):
                del self.docs[i]
                return SimpleNamespace(deleted_count=1)
        return SimpleNamespace(deleted_count=0)


class FakeDB:
    def __init__(self):
        self.users = FakeCollection()
        self.otps = FakeCollection()


@pytest.fixture
def test_settings():
    return Settings(
        mongodb_uri="mongodb://unused-in-tests",
        mongodb_db="krikbuzz_test",
        jwt_secret="test-secret-key-for-pytest-only-32chars",
        jwt_expire_minutes=60,
        admin_email="admin@krikbuzz.test",
        admin_password="AdminPassword123!",
        admin_name="Test Admin",
        brevo_api_key="test-brevo-key",
        brevo_sender_email="noreply@krikbuzz.test",
        brevo_sender_name="Krikbuzz Live",
        resend_api_key="",
        resend_sender_email="Krikbuzz Live <onboarding@resend.dev>",
        cors_origins=[],
        static_dir="",
    )


@pytest.fixture
def fake_db():
    return FakeDB()


@pytest.fixture
def sent_otps():
    return []


@pytest.fixture
async def app_client(test_settings, fake_db, sent_otps):
    async def fake_sender(email: str, name: str, otp: str, settings: Settings):
        sent_otps.append({"email": email, "name": name, "otp": otp})

    app = create_app(settings=test_settings, db=fake_db, otp_sender=fake_sender)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client
