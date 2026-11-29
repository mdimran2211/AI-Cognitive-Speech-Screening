"""
Phase 4: Cryptographic Audit Ledger & Tamper-Evident Hash Chain
================================================================
Implements an immutable, SHA-256 hash-linked audit trail for speech screening
reports, model inferences, and doctor access events.

Design Principles:
1. Zero PHI: Only cryptographic hashes, anonymized entity references, and event metadata.
2. Tamper-evident: Every block references the SHA-256 hash of its predecessor.
3. Hyperledger Fabric Readiness: Data structure mirrors Hyperledger Fabric chaincode
   transaction payloads (channel, tx_id, timestamp, creator, payload_hash, endorsements).
"""

import json
import hashlib
from datetime import datetime
from typing import Dict, Any, List, Optional, Tuple
from backend.database import get_connection

GENESIS_PREVIOUS_HASH = "0" * 64


def compute_sha256(data: bytes | str) -> str:
    """Calculate standard SHA-256 hexadecimal digest of bytes or UTF-8 string."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def compute_block_hash(
    block_index: int,
    timestamp: str,
    event_type: str,
    entity_id: str,
    actor_id: str,
    payload_hash: str,
    previous_hash: str,
    fabric_tx_id: str
) -> str:
    """Deterministic SHA-256 hash of all immutable block contents."""
    header = (
        f"{block_index}|{timestamp}|{event_type}|{entity_id}|"
        f"{actor_id}|{payload_hash}|{previous_hash}|{fabric_tx_id}"
    )
    return compute_sha256(header)


def init_ledger_db():
    """Ensure the audit_ledger table exists and has a genesis block."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS audit_ledger (
                block_index INTEGER PRIMARY KEY,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                previous_hash TEXT NOT NULL,
                block_hash TEXT NOT NULL,
                fabric_tx_id TEXT NOT NULL,
                channel_id TEXT DEFAULT 'cognitive-speech-channel',
                metadata_json TEXT DEFAULT '{}'
            )
        """)

        # Check if genesis block exists
        cursor.execute("SELECT COUNT(*) AS count FROM audit_ledger")
        row = cursor.fetchone()
        if row and row["count"] == 0:
            now_iso = datetime.now().isoformat()
            genesis_tx = f"tx_genesis_{compute_sha256('fabric_genesis_payload')[:24]}"
            genesis_payload_hash = compute_sha256("GENESIS_BLOCK_COGNITIVE_SPEECH_ANALYZER")
            genesis_block_hash = compute_block_hash(
                block_index=0,
                timestamp=now_iso,
                event_type="GENESIS",
                entity_id="SYSTEM-GENESIS",
                actor_id="SYSTEM",
                payload_hash=genesis_payload_hash,
                previous_hash=GENESIS_PREVIOUS_HASH,
                fabric_tx_id=genesis_tx
            )
            cursor.execute("""
                INSERT INTO audit_ledger (
                    block_index, timestamp, event_type, entity_id, actor_id,
                    payload_hash, previous_hash, block_hash, fabric_tx_id, metadata_json
                ) VALUES (0, ?, 'GENESIS', 'SYSTEM-GENESIS', 'SYSTEM', ?, ?, ?, ?, ?)
            """, (
                now_iso, genesis_payload_hash, GENESIS_PREVIOUS_HASH,
                genesis_block_hash, genesis_tx,
                json.dumps({"description": "Initial Genesis Block for Tamper-Evident Screening Audit Trail"})
            ))
        conn.commit()


def get_latest_block() -> Optional[Dict[str, Any]]:
    """Retrieve the most recent block in the hash chain."""
    init_ledger_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM audit_ledger ORDER BY block_index DESC LIMIT 1")
        row = cursor.fetchone()
        return dict(row) if row else None


def record_audit_event(
    event_type: str,
    entity_id: str,
    actor_id: str,
    payload_hash: str,
    metadata: Optional[Dict[str, Any]] = None,
    channel_id: str = "cognitive-speech-channel"
) -> Dict[str, Any]:
    """
    Appends a new immutable, hash-linked block to the audit ledger.
    Guarantees strict hash-chaining to the previous block.
    """
    init_ledger_db()
    latest = get_latest_block()
    if latest is None:
        init_ledger_db()
        latest = get_latest_block()

    next_index = (latest["block_index"] + 1) if latest else 0
    previous_hash = latest["block_hash"] if latest else GENESIS_PREVIOUS_HASH

    now_iso = datetime.now().isoformat()
    # Generate Hyperledger Fabric-compliant deterministic transaction identifier
    raw_tx_seed = f"{channel_id}:{next_index}:{now_iso}:{payload_hash}"
    fabric_tx_id = f"tx_{compute_sha256(raw_tx_seed)[:32]}"

    block_hash = compute_block_hash(
        block_index=next_index,
        timestamp=now_iso,
        event_type=event_type,
        entity_id=entity_id,
        actor_id=actor_id,
        payload_hash=payload_hash,
        previous_hash=previous_hash,
        fabric_tx_id=fabric_tx_id
    )

    clean_metadata = {k: v for k, v in (metadata or {}).items() if not str(k).startswith("_")}
    meta_json = json.dumps(clean_metadata)

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO audit_ledger (
                block_index, timestamp, event_type, entity_id, actor_id,
                payload_hash, previous_hash, block_hash, fabric_tx_id,
                channel_id, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            next_index, now_iso, event_type, entity_id, actor_id,
            payload_hash, previous_hash, block_hash, fabric_tx_id,
            channel_id, meta_json
        ))
        conn.commit()

    return {
        "block_index": next_index,
        "timestamp": now_iso,
        "event_type": event_type,
        "entity_id": entity_id,
        "actor_id": actor_id,
        "payload_hash": payload_hash,
        "previous_hash": previous_hash,
        "block_hash": block_hash,
        "fabric_tx_id": fabric_tx_id,
        "channel_id": channel_id,
        "metadata": clean_metadata
    }


def verify_ledger_chain() -> Dict[str, Any]:
    """
    Cryptographically verifies the entire hash chain from Genesis to head block.
    Recalculates every block hash and validates previous_hash links.
    Returns status, block count, and details.
    """
    init_ledger_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM audit_ledger ORDER BY block_index ASC")
        blocks = [dict(r) for r in cursor.fetchall()]

    if not blocks:
        return {
            "is_valid": False,
            "total_blocks": 0,
            "broken_at_block": None,
            "details": "Ledger is empty, no genesis block found."
        }

    expected_prev = GENESIS_PREVIOUS_HASH
    for i, block in enumerate(blocks):
        # 1. Verify sequence index
        if block["block_index"] != i:
            return {
                "is_valid": False,
                "total_blocks": len(blocks),
                "broken_at_block": block["block_index"],
                "details": f"Index gap detected: expected index {i}, found {block['block_index']}."
            }

        # 2. Verify previous hash pointer
        if block["previous_hash"] != expected_prev:
            return {
                "is_valid": False,
                "total_blocks": len(blocks),
                "broken_at_block": block["block_index"],
                "details": f"Hash chain broken at block #{block['block_index']}. "
                           f"Expected previous {expected_prev[:12]}..., found {block['previous_hash'][:12]}..."
            }

        # 3. Recalculate and verify block hash
        recalc_hash = compute_block_hash(
            block_index=block["block_index"],
            timestamp=block["timestamp"],
            event_type=block["event_type"],
            entity_id=block["entity_id"],
            actor_id=block["actor_id"],
            payload_hash=block["payload_hash"],
            previous_hash=block["previous_hash"],
            fabric_tx_id=block["fabric_tx_id"]
        )

        if recalc_hash != block["block_hash"]:
            return {
                "is_valid": False,
                "total_blocks": len(blocks),
                "broken_at_block": block["block_index"],
                "details": f"Tampering detected! Block #{block['block_index']} hash mismatch."
            }

        expected_prev = block["block_hash"]

    return {
        "is_valid": True,
        "total_blocks": len(blocks),
        "broken_at_block": None,
        "head_block_index": blocks[-1]["block_index"],
        "head_block_hash": blocks[-1]["block_hash"],
        "details": f"All {len(blocks)} blocks cryptographically verified. Hash chain is intact and tamper-evident."
    }


def get_audit_trail(
    entity_id: Optional[str] = None,
    actor_id: Optional[str] = None,
    event_type: Optional[str] = None,
    limit: int = 50
) -> List[Dict[str, Any]]:
    """Retrieve filtered audit ledger events (newest first)."""
    init_ledger_db()
    with get_connection() as conn:
        cursor = conn.cursor()
        query = "SELECT * FROM audit_ledger WHERE 1=1"
        params = []

        if entity_id:
            query += " AND entity_id = ?"
            params.append(entity_id)
        if actor_id:
            query += " AND actor_id = ?"
            params.append(actor_id)
        if event_type:
            query += " AND event_type = ?"
            params.append(event_type)

        query += " ORDER BY block_index DESC LIMIT ?"
        params.append(limit)

        cursor.execute(query, params)
        rows = cursor.fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
            result.append(d)
        return result


def verify_report_integrity(analysis_id: int, file_bytes: bytes) -> Dict[str, Any]:
    """
    Recalculates the SHA-256 hash of an uploaded report file and compares
    it with the immutable audit ledger block recorded at creation.
    """
    actual_hash = compute_sha256(file_bytes)
    entity_id = f"ANALYSIS-{analysis_id}"

    events = get_audit_trail(entity_id=entity_id, limit=20)
    # Filter for report generation or download events
    report_events = [e for e in events if e["event_type"] in ("REPORT_GENERATED", "DOCTOR_REPORT_ACCESSED")]

    if not report_events:
        return {
            "analysis_id": analysis_id,
            "is_authentic": False,
            "calculated_hash": actual_hash,
            "recorded_hash": None,
            "status": "NOT_FOUND",
            "message": f"No cryptographic ledger record found for report {entity_id}."
        }

    # Compare with recorded payload_hash (matching newest creation event)
    target_event = report_events[-1]  # earliest generation event
    for e in reversed(report_events):
        if e["event_type"] == "REPORT_GENERATED":
            target_event = e
            break

    recorded_hash = target_event["payload_hash"]
    matches = (actual_hash.lower() == recorded_hash.lower())

    # Check chain integrity as well
    chain_check = verify_ledger_chain()

    return {
        "analysis_id": analysis_id,
        "is_authentic": matches,
        "status": "VERIFIED_AUTHENTIC" if matches else "MODIFIED_TAMPERED",
        "calculated_hash": actual_hash,
        "recorded_hash": recorded_hash,
        "recorded_at": target_event["timestamp"],
        "block_index": target_event["block_index"],
        "block_hash": target_event["block_hash"],
        "fabric_tx_id": target_event["fabric_tx_id"],
        "ledger_chain_intact": chain_check["is_valid"],
        "message": (
            "Cryptographic signature match: Report is 100% genuine and unaltered."
            if matches else
            "Cryptographic signature MISMATCH: This report file has been modified or tampered with!"
        )
    }
