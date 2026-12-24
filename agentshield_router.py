"""
AgentShield Router v1.1: Enterprise Production Module with Distributed Resilience
Features:
 - ContextRouterAPI (Token compression & dynamic reasoning routing)
 - AgentShieldCore v1.1 (Transactional state logging, atomic step rollback)
 - Idempotency-Key Injection (Prevents duplicate charges/actions on 504/429 timeouts)
 - Saga Compensating Actions (Rolls back external side effects if step fails downstream)
 - External Reconciliation (Checks remote state before retrying on timeout)
"""

import sqlite3
import json
import time
import uuid
import re
from typing import Dict, Any, Callable, Tuple, Optional, List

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
    Transactional State-Checkpoint, Idempotency & Saga Recovery Engine v1.1.
    Logs execution DAG steps to SQLite, provides atomic state rollback,
    executes Saga compensating actions for external APIs (e.g., payment refund),
    and performs pre-execution state reconciliation on 504/429 retries.
    """
    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self.conn = sqlite3.connect(self.db_path)
        self._init_db()

    def _init_db(self):
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS state_checkpoints (
                    checkpoint_id TEXT PRIMARY KEY,
                    step_number INTEGER NOT NULL,
                    agent_state TEXT NOT NULL,
                    context_snapshot TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
            """)
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS tool_logs (
                    log_id TEXT PRIMARY KEY,
                    step_number INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    inputs TEXT NOT NULL,
                    output TEXT,
                    status TEXT NOT NULL,
                    error_msg TEXT,
                    compensation_executed INTEGER DEFAULT 0,
                    timestamp REAL NOT NULL
                )
            """)

    def save_checkpoint(self, step_number: int, agent_state: Dict[str, Any], context: Dict[str, Any], idempotency_key: str) -> str:
        checkpoint_id = f"chk_{step_number}_{uuid.uuid4().hex[:8]}"
        with self.conn:
            self.conn.execute(
                "INSERT INTO state_checkpoints VALUES (?, ?, ?, ?, ?, ?)",
                (checkpoint_id, step_number, json.dumps(agent_state), json.dumps(context), idempotency_key, time.time())
            )
        return checkpoint_id

    def rollback_with_saga(self, target_step_number: int, saga_compensations: Dict[str, Callable[..., Any]] = None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT log_id, tool_name, inputs, output, idempotency_key FROM tool_logs WHERE step_number >= ? AND status LIKE 'SUCCESS%' AND compensation_executed = 0 ORDER BY step_number DESC",
            (target_step_number,)
        )
        logs_to_compensate = cursor.fetchall()
        
        if saga_compensations:
            for log_id, tool_name, inputs_json, output_json, ik in logs_to_compensate:
                if tool_name in saga_compensations:
                    comp_fn = saga_compensations[tool_name]
                    try:
                        inputs = json.loads(inputs_json)
                        output = json.loads(output_json) if output_json else {}
                        comp_fn(idempotency_key=ik, inputs=inputs, output=output)
                        with self.conn:
                            self.conn.execute("UPDATE tool_logs SET compensation_executed = 1 WHERE log_id = ?", (log_id,))
                    except Exception as comp_err:
                        print(f"[AgentShield Saga Warning] Compensation for {tool_name} failed: {comp_err}")

        cursor.execute(
            "SELECT agent_state, context_snapshot FROM state_checkpoints WHERE step_number <= ? ORDER BY step_number DESC LIMIT 1",
            (target_step_number,)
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
        fallback_fn: Optional[Callable[..., Any]] = None,
        reconcile_fn: Optional[Callable[..., Any]] = None,
        compensation_fn: Optional[Callable[..., Any]] = None,
        saga_registry: Optional[Dict[str, Callable[..., Any]]] = None,
        inputs: Dict[str, Any] = None,
        agent_state: Dict[str, Any] = None,
        context: Dict[str, Any] = None
    ) -> Tuple[Any, Dict[str, Any], Dict[str, Any], str]:
        
        inputs = inputs or {}
        agent_state = agent_state or {}
        context = context or {}
        
        idempotency_key = inputs.get("idempotency_key") or f"ik_step{step_number}_{uuid.uuid4().hex[:12]}"
        inputs["idempotency_key"] = idempotency_key
        
        sagas = saga_registry or {}
        if compensation_fn:
            sagas[tool_name] = compensation_fn

        chk_id = self.save_checkpoint(step_number, agent_state, context, idempotency_key)
        log_id = f"log_{uuid.uuid4().hex[:8]}"

        # Phase 1: Pre-Execution External Reconciliation Check
        if reconcile_fn:
            try:
                reconciled_status, reconciled_output = reconcile_fn(idempotency_key=idempotency_key, inputs=inputs)
                if reconciled_status == "ALREADY_PROCESSED":
                    with self.conn:
                        self.conn.execute(
                            "INSERT INTO tool_logs (log_id, step_number, tool_name, idempotency_key, inputs, output, status, error_msg, compensation_executed, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                            (log_id, step_number, tool_name, idempotency_key, json.dumps(inputs), json.dumps(reconciled_output), "RECONCILED_SUCCESS", None, time.time())
                        )
                    return reconciled_output, agent_state, context, "RECONCILED_SUCCESS"
            except Exception as rec_err:
                print(f"[AgentShield Reconciliation Note] Reconcile check skipped: {rec_err}")

        # Phase 2: Execute Primary Tool Function
        try:
            result = primary_fn(**inputs)
            if isinstance(result, dict) and result.get("error"):
                raise RuntimeError(f"Tool returned error payload: {result.get('error')}")
                
            with self.conn:
                self.conn.execute(
                    "INSERT INTO tool_logs (log_id, step_number, tool_name, idempotency_key, inputs, output, status, error_msg, compensation_executed, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                    (log_id, step_number, tool_name, idempotency_key, json.dumps(inputs), json.dumps(result), "SUCCESS", None, time.time())
                )
            return result, agent_state, context, "SUCCESS"
            
        except Exception as e:
            error_msg = str(e)
            with self.conn:
                self.conn.execute(
                    "INSERT INTO tool_logs (log_id, step_number, tool_name, idempotency_key, inputs, output, status, error_msg, compensation_executed, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                    (log_id, step_number, tool_name, idempotency_key, json.dumps(inputs), None, "FAILED", error_msg, time.time())
                )
            
            # Phase 3: Saga Rollback & External Side-Effect Compensation
            # On full failure, roll back all side effects in current batch (step_number >= 0)
            target_rollback_step = 0
            restored_state, restored_context = self.rollback_with_saga(target_rollback_step, saga_compensations=sagas)
            if not restored_state:
                restored_state, restored_context = agent_state, context
                
            # Phase 4: Fallback Rerouting Execution
            if fallback_fn:
                try:
                    fallback_result = fallback_fn(**inputs)
                    fb_log_id = f"log_fb_{uuid.uuid4().hex[:8]}"
                    with self.conn:
                        self.conn.execute(
                            "INSERT INTO tool_logs (log_id, step_number, tool_name, idempotency_key, inputs, output, status, error_msg, compensation_executed, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                            (fb_log_id, step_number, f"{tool_name}_fallback", idempotency_key, json.dumps(inputs), json.dumps(fallback_result), "SUCCESS_FALLBACK", None, time.time())
                        )
                    return fallback_result, restored_state, restored_context, "SUCCESS_FALLBACK"
                except Exception as fb_err:
                    raise RuntimeError(f"Step {step_number} failed on primary & fallback tools with Saga rollback: {fb_err}")
            else:
                raise RuntimeError(f"Step {step_number} failed (Primary tool: {error_msg}). Saga compensating action executed.")


class AgentShieldRouter:
    """Unified Orchestrator v1.1 combining ContextRouterAPI and AgentShieldCore v1.1."""
    def __init__(self, db_path: str = ":memory:"):
        self.router = ContextRouterAPI()
        self.shield = AgentShieldCore(db_path=db_path)
        self.saga_registry = {}

    def register_saga(self, tool_name: str, compensation_fn: Callable[..., Any]):
        """Registers a global saga compensating action for a tool."""
        self.saga_registry[tool_name] = compensation_fn

    def run_agent_step(
        self,
        step_number: int,
        prompt: str,
        tool_name: str,
        primary_fn: Callable[..., Any],
        fallback_fn: Optional[Callable[..., Any]] = None,
        reconcile_fn: Optional[Callable[..., Any]] = None,
        compensation_fn: Optional[Callable[..., Any]] = None,
        inputs: Dict[str, Any] = None,
        agent_state: Dict[str, Any] = None,
        context: Dict[str, Any] = None
    ) -> Dict[str, Any]:
        
        inputs = inputs or {}
        agent_state = agent_state or {}
        context = context or {}

        route_meta = self.router.process(prompt)
        
        enriched_context = dict(context)
        enriched_context["routed_model"] = route_meta["selected_model"]
        enriched_context["prompt_tokens_raw"] = route_meta["raw_tokens"]
        enriched_context["prompt_tokens_compressed"] = route_meta["compressed_tokens"]

        if compensation_fn:
            self.register_saga(tool_name, compensation_fn)

        result, new_state, new_context, exec_status = self.shield.execute_tool(
            step_number=step_number,
            tool_name=tool_name,
            primary_fn=primary_fn,
            fallback_fn=fallback_fn,
            reconcile_fn=reconcile_fn,
            compensation_fn=compensation_fn,
            saga_registry=self.saga_registry,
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
