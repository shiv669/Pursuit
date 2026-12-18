"""Optimistic event repository with atomic transition receipts."""

from __future__ import annotations

from dataclasses import fields, is_dataclass
from enum import Enum
import json
from threading import RLock
from typing import Protocol

import pursuit_core as core
import pursuit_recovery as recovery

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
               request_hash: str, outcome: dict) -> bool: ...


class InMemoryRepository:
    """Thread-safe local repository used by tests and CLI simulation."""
    def __init__(self):
        self._states = {}
        self._receipts = {}
        self._lock = RLock()

    def read(self, event_id):
        with self._lock:
            row = self._states.get(event_id)
            return None if row is None else (row[0], json.loads(row[1]))

    def receipt(self, event_id, command_id):
        with self._lock:
            return self._receipts.get((event_id, command_id))

    def commit(self, event_id, expected_revision, state, command_id, request_hash, outcome):
        with self._lock:
            prior = self._states.get(event_id)
            current = None if prior is None else prior[0]
            if current != expected_revision or (event_id, command_id) in self._receipts:
                return False
            revision = 1 if current is None else current + (state is not None)
            if state is not None:
                blob = canonical(state)
                self._check_size(event_id, revision, blob)
                self._states[event_id] = (revision, blob)
            self._receipts[event_id, command_id] = {"request_hash": request_hash, "outcome": outcome}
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
    def __init__(self, client, table_name: str):
        self.client, self.table_name = client, table_name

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

    def commit(self, event_id, expected_revision, state, command_id, request_hash, outcome):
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
