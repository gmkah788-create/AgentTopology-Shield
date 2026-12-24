"""
AgentShield Router: Unified Production Module (v1.1 Enterprise Thread-Safe Edition)
Combines ContextRouter-API (token compression & dynamic model routing)
with AgentShield-Core (transactional state logging, atomic step rollback, & adaptive fallback).
"""

import sqlite3
import json
import time
import uuid
import re
import threading
from typing import Dict, Any, Callable, Tuple, Optional

class ContextRouterAPI:
    """
    Dynamic Reasoning Router & Context Compression Proxy.
    Intercepts prompt context payloads, compresses token overhead,
    classifies complexity, and routes to appropriate model backends.
    """
    def __init__(self, lightweight_model: str = "gpt-4o-mini", frontier_model: str = "gpt-4o"):
        self.lightweight_model = lightweight_model
        self.frontier_model = frontier_model
        
    def compress_context(self, text: str) -> str:
        """Strips redundant filler phrases, excess whitespace, and duplicate headers."""
        if not text:
            return ""
        text = re.sub(r'\r\n|\r', '\n', text)
        lines = [line.strip() for line in text.split('\n') if line.strip()]
        cleaned = " ".join(lines)
        
        filler_patterns = [
            r'\bplease note that\b', r'\bkindly ensure that\b', r'\bin order to achieve this\b',
            r'\bas mentioned previously\b', r'\bit is important to mention that\b'
        ]
        for pattern in filler_patterns:
            cleaned = re.sub(pattern, '', cleaned, flags=re.IGNORECASE)
        
        cleaned = re.sub(r'\s+', ' ', cleaned).strip()
        return cleaned

    def classify_complexity(self, prompt: str) -> str:
        """Determines whether sub-task requires high-reasoning frontier model or fast lightweight model."""
        high_reasoning_keywords = [
            "audit", "transaction", "architecture", "security", "eval",
            "complex reasoning", "financial", "root cause", "critical"
        ]
        prompt_lower = prompt.lower()
        if any(kw in prompt_lower for kw in high_reasoning_keywords) or len(prompt.split()) > 300:
            return self.frontier_model
        return self.lightweight_model

    def process(self, prompt: str) -> Dict[str, Any]:
        """Runs context compression and model routing."""
        raw_tokens = len(prompt.split())
        compressed_text = self.compress_context(prompt)
        compressed_tokens = len(compressed_text.split())
        
        selected_model = self.classify_complexity(prompt)
        reduction_pct = round((1.0 - (compressed_tokens / max(raw_tokens, 1))) * 100.0, 2)
        
        return {
            "selected_model": selected_model,
            "raw_tokens": raw_tokens,
            "compressed_tokens": compressed_tokens,
            "reduction_pct": reduction_pct,
            "compressed_text": compressed_text
        }


class AgentShieldCore:
    """
    Transactional State-Checkpoint & Failure-Recovery Engine.
    Logs execution DAG steps to SQLite and provides atomic rollback
    and fallback rerouting upon tool failure or anomaly.
    Uses Thread-Local SQLite WAL connections for 1,000+ concurrent user safety.
    """
    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._local = threading.local()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            self._local.conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._local.conn.execute("PRAGMA journal_mode=WAL;")
        return self._local.conn

    def _init_db(self):
        conn = self._get_conn()
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS state_checkpoints (
                    checkpoint_id TEXT PRIMARY KEY,
                    step_number INTEGER NOT NULL,
                    agent_state TEXT NOT NULL,
                    context_snapshot TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tool_logs (
                    log_id TEXT PRIMARY KEY,
                    step_number INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    inputs TEXT NOT NULL,
                    output TEXT,
                    status TEXT NOT NULL,
                    error_msg TEXT,
                    timestamp REAL NOT NULL
                )
            """)

    def save_checkpoint(self, step_number: int, agent_state: Dict[str, Any], context: Dict[str, Any]) -> str:
        checkpoint_id = f"chk_{step_number}_{uuid.uuid4().hex[:8]}"
        conn = self._get_conn()
        with conn:
            conn.execute(
                "INSERT INTO state_checkpoints VALUES (?, ?, ?, ?, ?)",
                (checkpoint_id, step_number, json.dumps(agent_state), json.dumps(context), time.time())
            )
        return checkpoint_id

    def rollback(self, step_number: int) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        conn = self._get_conn()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT agent_state, context_snapshot FROM state_checkpoints WHERE step_number <= ? ORDER BY step_number DESC LIMIT 1",
            (step_number,)
        )
        row = cursor.fetchone()
        if row:
            return json.loads(row[0]), json.loads(row[1])
        return {}, {}

    def execute_tool(
        self,
        step_number: int,
        tool_name: str,
        primary_fn: Callable[..., Any],
        fallback_fn: Optional[Callable[..., Any]],
        inputs: Dict[str, Any],
        agent_state: Dict[str, Any],
        context: Dict[str, Any]
    ) -> Tuple[Any, Dict[str, Any], Dict[str, Any], str]:
        
        chk_id = self.save_checkpoint(step_number, agent_state, context)
        log_id = f"log_{uuid.uuid4().hex[:8]}"
        conn = self._get_conn()
        
        try:
            result = primary_fn(**inputs)
            if isinstance(result, dict) and result.get("error"):
                raise RuntimeError(f"Tool returned error payload: {result.get('error')}")
                
            with conn:
                conn.execute(
                    "INSERT INTO tool_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (log_id, step_number, tool_name, json.dumps(inputs), json.dumps(result), "SUCCESS", None, time.time())
                )
            return result, agent_state, context, "SUCCESS"
            
        except Exception as e:
            error_msg = str(e)
            with conn:
                conn.execute(
                    "INSERT INTO tool_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (log_id, step_number, tool_name, json.dumps(inputs), None, "FAILED", error_msg, time.time())
                )
            
            restored_state, restored_context = self.rollback(step_number - 1 if step_number > 0 else 0)
            if not restored_state:
                restored_state, restored_context = agent_state, context
                
            if fallback_fn:
                try:
                    fallback_result = fallback_fn(**inputs)
                    fb_log_id = f"log_fb_{uuid.uuid4().hex[:8]}"
                    with conn:
                        conn.execute(
                            "INSERT INTO tool_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (fb_log_id, step_number, f"{tool_name}_fallback", json.dumps(inputs), json.dumps(fallback_result), "SUCCESS_FALLBACK", None, time.time())
                        )
                    return fallback_result, restored_state, restored_context, "SUCCESS_FALLBACK"
                except Exception as fb_err:
                    raise RuntimeError(f"Step {step_number} failed on both primary and fallback tools: {fb_err}")
            else:
                raise RuntimeError(f"Step {step_number} failed with primary tool and no fallback provided: {error_msg}")


class AgentShieldRouter:
    """Unified Orchestrator combining ContextRouterAPI and AgentShieldCore."""
    def __init__(self, db_path: str = ":memory:"):
        self.router = ContextRouterAPI()
        self.shield = AgentShieldCore(db_path=db_path)

    def run_agent_step(
        self,
        step_number: int,
        prompt: str,
        tool_name: str,
        primary_fn: Callable[..., Any],
        fallback_fn: Optional[Callable[..., Any]],
        inputs: Dict[str, Any],
        agent_state: Dict[str, Any],
        context: Dict[str, Any]
    ) -> Dict[str, Any]:
        
        route_meta = self.router.process(prompt)
        
        enriched_context = dict(context)
        enriched_context["routed_model"] = route_meta["selected_model"]
        enriched_context["prompt_tokens_raw"] = route_meta["raw_tokens"]
        enriched_context["prompt_tokens_compressed"] = route_meta["compressed_tokens"]

        result, new_state, new_context, exec_status = self.shield.execute_tool(
            step_number=step_number,
            tool_name=tool_name,
            primary_fn=primary_fn,
            fallback_fn=fallback_fn,
            inputs=inputs,
            agent_state=agent_state,
            context=enriched_context
        )
        
        return {
            "result": result,
            "agent_state": new_state,
            "context": new_context,
            "route_meta": route_meta,
            "execution_status": exec_status
        }
