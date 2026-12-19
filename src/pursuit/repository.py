"""Optimistic event repository with atomic transition receipts."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from enum import Enum
from hashlib import sha256
import hmac
import json
from threading import RLock
from typing import Protocol

from . import core as core
from . import recovery as recovery

MAX_ITEM_BYTES = 400 * 1024
TYPE_MAP = {c.__name__: c for c in (
    core.Activity, core.Event, core.Plan, recovery.CommitmentVersion,
    recovery.AcceptedPlan, recovery.ObservedDisruption, recovery.ProposedChange,
    recovery.ApprovalRequirement, recovery.Approval, recovery.RecoveryProposal)}
ENUM_MAP = {c.__name__: c for c in (core.State, recovery.ProposalState)}


def encode(value):
    if isinstance(value, Enum):
        return {"$enum": type(value).__name__, "value": value.value}
    if is_dataclass(value):
        return {"$type": type(value).__name__, **{f.name: encode(getattr(value, f.name)) for f in fields(value)}}
    if isinstance(value, tuple):
        return {"$tuple": [encode(x) for x in value]}
    if isinstance(value, set) or isinstance(value, frozenset):
        return {"$set": sorted(encode(x) for x in value)}
    if isinstance(value, dict):
        return {str(k): encode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [encode(x) for x in value]
    return value


def decode(value):
    if isinstance(value, list):
        return [decode(x) for x in value]
    if not isinstance(value, dict):
        return value
    if "$tuple" in value:
        return tuple(decode(x) for x in value["$tuple"])
    if "$set" in value:
        return set(decode(x) for x in value["$set"])
    if "$enum" in value:
        return ENUM_MAP[value["$enum"]](value["value"])
    if "$type" in value:
        cls = TYPE_MAP[value["$type"]]
        return cls(**{k: decode(v) for k, v in value.items() if k != "$type"})
    return {k: decode(v) for k, v in value.items()}


def canonical(value) -> str:
    return json.dumps(encode(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def store_snapshot(store: recovery.RecoveryStore) -> dict:
    return {
        "active": store.active, "authorized": tuple(sorted(store.authorized)),
        "assumptions": dict(store.assumptions), "event": store.event,
        "approval_scope": store.approval_scope, "observed_starts": dict(store.observed_starts),
        "disruptions": store.disruptions, "proposals": dict(store.proposals),
        "approvals": {p: dict(a) for p, a in store.approvals.items()},
        "blocked": store.blocked, "generation": store._generation,
    }


def store_restore(snapshot: dict) -> recovery.RecoveryStore:
    snap = decode(json.loads(snapshot) if isinstance(snapshot, str) else snapshot)
    # The constructor seeds initial assumption versions; restore must preserve the
    # persisted versions instead of reseeding them from the static event model.
    store = recovery.RecoveryStore(snap["active"], set(snap["authorized"]), snap["assumptions"],
                                   None, snap["approval_scope"])
    store._event = snap["event"]
    store.observed_starts = dict(snap["observed_starts"])
    store._disruptions = list(snap["disruptions"])
    store._proposals = dict(snap["proposals"])
    store._approvals = {p: dict(a) for p, a in snap["approvals"].items()}
    store._blocked = set(snap["blocked"])
    store._generation = snap["generation"]
    return store


class Repository(Protocol):
    def read(self, event_id: str): ...
    def receipt(self, event_id: str, command_id: str): ...
    def commit(self, event_id: str, expected_revision: int | None, state, command_id: str,
               request_hash: str, outcome: dict, whatsapp_registration=None) -> bool: ...


class InMemoryRepository:
    """Thread-safe local repository used by tests and CLI simulation."""
    def __init__(self):
        self._states = {}
        self._receipts = {}
        self._whatsapp = {}
        self._notification_claims = set()
        self.phone_hash_key = b"pursuit-local-phone-digest-key"
        self._lock = RLock()

    def read(self, event_id):
        with self._lock:
            row = self._states.get(event_id)
            return None if row is None else (row[0], json.loads(row[1]))

    def receipt(self, event_id, command_id):
        with self._lock:
            return self._receipts.get((event_id, command_id))

    def commit(self, event_id, expected_revision, state, command_id, request_hash, outcome, whatsapp_registration=None):
        with self._lock:
            prior = self._states.get(event_id)
            current = None if prior is None else prior[0]
            if current != expected_revision or (event_id, command_id) in self._receipts:
                return False
            if whatsapp_registration:
                phone, owner_event, subject, participant = whatsapp_registration
                phone_key = hmac.new(self.phone_hash_key, phone.encode(), "sha256").hexdigest()
                prior_phone = self._whatsapp.get(phone_key)
                if prior_phone is not None and prior_phone != (owner_event, subject, participant):
                    return False
            revision = 1 if current is None else current + (state is not None)
            if state is not None:
                blob = canonical(state)
                self._check_size(event_id, revision, blob)
                self._states[event_id] = (revision, blob)
            if whatsapp_registration:
                self._whatsapp[phone_key] = (owner_event, subject, participant)
            self._receipts[event_id, command_id] = {"request_hash": request_hash, "outcome": outcome}
            return True

    def prepare_whatsapp_registration(self, phone, event_id, subject, participant):
        existing = self.find_whatsapp(phone)
        row = (event_id, subject, participant)
        if existing == row:
            return None
        if existing is not None:
            raise ValueError("WhatsApp number is already registered to another event participant")
        return (phone, event_id, subject, participant)

    def register_whatsapp(self, phone, event_id, subject, participant):
        key = hmac.new(self.phone_hash_key, phone.encode(), "sha256").hexdigest()
        row = (event_id, subject, participant)
        with self._lock:
            if key in self._whatsapp and self._whatsapp[key] != row:
                raise ValueError("WhatsApp number is already registered to another event participant")
            self._whatsapp[key] = row

    def find_whatsapp(self, phone):
        with self._lock:
            key = hmac.new(self.phone_hash_key, phone.encode(), "sha256").hexdigest()
            return self._whatsapp.get(key)

    def claim_notification(self, event_id, proposal_id, participant, generation=1):
        key = (event_id, proposal_id, generation, participant)
        with self._lock:
            if key in self._notification_claims:
                return False
            self._notification_claims.add(key)
            return True

    @staticmethod
    def _check_size(event_id, revision, blob):
        row_bytes = len(canonical({"PK": f"EVENT#{event_id}", "SK": "STATE",
                                   "revision": revision, "state": blob}).encode("utf-8"))
        if row_bytes > MAX_ITEM_BYTES:
            raise ValueError(f"event aggregate is {row_bytes} bytes, over DynamoDB's 400 KiB item limit")

    @property
    def serialized_size(self):
        with self._lock:
            return max((len(blob.encode("utf-8")) for _, blob in self._states.values()), default=0)


class DynamoDBRepository:
    """Single-item aggregate plus receipt rows, updated in one DynamoDB transaction."""
    def __init__(self, client, table_name: str, phone_hash_key: bytes | None = None):
        self.client, self.table_name = client, table_name
        self.phone_hash_key = phone_hash_key

    @staticmethod
    def _key(event_id, suffix="STATE"):
        return {"PK": {"S": f"EVENT#{event_id}"}, "SK": {"S": suffix}}

    def read(self, event_id):
        response = self.client.get_item(TableName=self.table_name, Key=self._key(event_id), ConsistentRead=True)
        item = response.get("Item")
        return None if not item else (int(item["revision"]["N"]), json.loads(item["state"]["S"]))

    def receipt(self, event_id, command_id):
        response = self.client.get_item(TableName=self.table_name,
            Key=self._key(event_id, f"COMMAND#{command_id}"), ConsistentRead=True)
        item = response.get("Item")
        if not item:
            return None
        return {"request_hash": item["request_hash"]["S"], "outcome": json.loads(item["outcome"]["S"])}

    @staticmethod
    def _private_key(namespace, value):
        digest = sha256(value.encode("utf-8")).hexdigest()
        return {"PK": {"S": f"{namespace}#{digest}"}, "SK": {"S": "RECORD"}}

    def _phone_key(self, phone):
        if not self.phone_hash_key:
            raise RuntimeError("WhatsApp registration digest key is unavailable")
        digest = hmac.new(self.phone_hash_key, phone.encode("utf-8"), "sha256").hexdigest()
        return {"PK": {"S": f"WHATSAPP#{digest}"}, "SK": {"S": "RECORD"}}

    def prepare_whatsapp_registration(self, phone, event_id, subject, participant):
        existing = self.find_whatsapp(phone)
        row = (event_id, subject, participant)
        if existing == row:
            return None
        if existing is not None:
            raise ValueError("WhatsApp number is already registered to another event participant")
        return (phone, event_id, subject, participant)

    def register_whatsapp(self, phone, event_id, subject, participant):
        key = self._phone_key(phone)
        item = {**key, "kind": {"S": "WHATSAPP_REGISTRATION"},
                "event_id": {"S": event_id}, "subject": {"S": subject},
                "participant": {"S": participant}}
        try:
            self.client.put_item(TableName=self.table_name, Item=item,
                ConditionExpression="attribute_not_exists(PK)")
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code != "ConditionalCheckFailedException":
                raise
            existing = self.client.get_item(TableName=self.table_name, Key=key,
                ConsistentRead=True).get("Item", {})
            if (existing.get("event_id", {}).get("S"), existing.get("subject", {}).get("S"),
                    existing.get("participant", {}).get("S")) != (event_id, subject, participant):
                raise ValueError("WhatsApp number is already registered to another event participant")

    def find_whatsapp(self, phone):
        item = self.client.get_item(TableName=self.table_name,
            Key=self._phone_key(phone), ConsistentRead=True).get("Item")
        if not item or item.get("kind", {}).get("S") != "WHATSAPP_REGISTRATION":
            return None
        return (item["event_id"]["S"], item["subject"]["S"], item["participant"]["S"])

    def claim_notification(self, event_id, proposal_id, participant, generation=1):
        identity = f"{event_id}\0{proposal_id}\0{generation}\0{participant}"
        key = self._private_key("WHATSAPP_NOTICE", identity)
        try:
            self.client.put_item(TableName=self.table_name,
                Item={**key, "kind": {"S": "WHATSAPP_NOTICE"}},
                ConditionExpression="attribute_not_exists(PK)")
            return True
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException":
                return False
            raise

    def commit(self, event_id, expected_revision, state, command_id, request_hash, outcome, whatsapp_registration=None):
        receipt_key = self._key(event_id, f"COMMAND#{command_id}")
        receipt_item = {**receipt_key, "kind": {"S": "COMMAND"},
                        "request_hash": {"S": request_hash},
                        "outcome": {"S": json.dumps(outcome, sort_keys=True, separators=(",", ":"))}}
        actions = []
        if expected_revision is None:
            if state is None:
                raise ValueError("cannot write receipt for a missing event")
            self._check_size(event_id, 1, canonical(state))
            state_item = {**self._key(event_id), "kind": {"S": "STATE"}, "revision": {"N": "1"},
                          "state": {"S": canonical(state)}}
            actions.append({"Put": {"TableName": self.table_name, "Item": state_item,
                "ConditionExpression": "attribute_not_exists(PK)"}})
        elif state is None and expected_revision is None:
            actions.append({"ConditionCheck": {"TableName": self.table_name,
                "Key": self._key(event_id), "ConditionExpression": "attribute_not_exists(PK)"}})
        elif state is None and expected_revision is None:
            actions.append({"ConditionCheck": {"TableName": self.table_name,
                "Key": self._key(event_id), "ConditionExpression": "attribute_not_exists(PK)"}})
        elif state is None:
            actions.append({"ConditionCheck": {"TableName": self.table_name,
                "Key": self._key(event_id), "ConditionExpression": "revision = :expected",
                "ExpressionAttributeValues": {":expected": {"N": str(expected_revision)}}}})
        else:
            revision = expected_revision + 1
            blob = canonical(state)
            self._check_size(event_id, revision, blob)
            state_item = {**self._key(event_id), "kind": {"S": "STATE"}, "revision": {"N": str(revision)},
                          "state": {"S": blob}}
            actions.append({"Put": {"TableName": self.table_name, "Item": state_item,
                "ConditionExpression": "revision = :expected",
                "ExpressionAttributeValues": {":expected": {"N": str(expected_revision)}}}})
        if whatsapp_registration:
            phone, owner_event, subject, participant = whatsapp_registration
            phone_key = self._phone_key(phone)
            registration_item = {**phone_key, "kind": {"S": "WHATSAPP_REGISTRATION"},
                "event_id": {"S": owner_event}, "subject": {"S": subject},
                "participant": {"S": participant}}
            actions.append({"Put": {"TableName": self.table_name, "Item": registration_item,
                "ConditionExpression": "attribute_not_exists(PK)"}})
        actions.append({"Put": {"TableName": self.table_name, "Item": receipt_item,
            "ConditionExpression": "attribute_not_exists(PK)"}})
        try:
            self.client.transact_write_items(TransactItems=actions)
            return True
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            if code == "ConditionalCheckFailedException":
                return False
            if code == "TransactionCanceledException":
                reasons = getattr(exc, "response", {}).get("CancellationReasons", [])
                retryable = {"ConditionalCheckFailed", "TransactionConflict"}
                if any(reason.get("Code") in retryable for reason in reasons):
                    return False
            raise

    @staticmethod
    def _check_size(event_id, revision, blob):
        InMemoryRepository._check_size(event_id, revision, blob)
