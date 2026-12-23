# AgentTopology-Shield Multi-Agent Framework

AgentTopology-Shield is a fault-tolerant multi-agent architecture with 7 specialized agents and modular skills.

## 7 Specialized AI Agents Architecture

1. Orchestrator Master Agent: Task Planner and execution workflow engine.
2. ContextRouter Agent: Token compression and model selection specialist.
3. State & Rollback Shield Agent: State ledger for atomic state rollbacks.
4. Tool Schema & Validator Agent: Pre-execution guard and schema repair.
5. Memory Graph Agent: Long-context recall and dual-memory system.
6. Consensus & Verification Agent: Factual evaluator and self-reflection engine.
7. HITL Guard Agent: Human-in-the-loop escalation safety.

## Modular Skills Matrix

- skill_token_pruning: Token compression engine.
- skill_dag_snapshot: SQLite state snapshotting.
- skill_atomic_rollback: Pre-step memory state restoration.
- skill_schema_repair: JSON schema validator and auto-repair.
- skill_dual_memory_graph: Semantic facts and episodic memory graph.
- skill_model_router: Task complexity classifier.

## Quick Start

Run `python3 agentshield_multiagent.py` to execute the multi-agent workflow.
