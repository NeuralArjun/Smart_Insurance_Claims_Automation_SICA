"""LangGraph owns workflow state. Human gates use interrupt(); resumes come only from the API.

Thread identity is tenant + claim id, checkpointed to disk so a restart loses nothing.
"""
import sqlite3
import threading
from collections import defaultdict
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from ..config import DATA_DIR, TENANT
from ..db import session_scope
from ..models import User
from ..services import DomainError, audit, checks, claims, docintel, rules, verification
from ..services.notifications import notify
from . import tools


class ClaimWorkflowState(TypedDict, total=False):
    claim_id: str
    categories: dict
    readable: bool
    candidates: list
    values: dict
    policy: dict | None
    duplicates: dict
    outcome: dict
    action: str


def validate_intake(state):
    with session_scope() as s:
        if not claims.stored_documents(s, state["claim_id"]):
            raise DomainError("Upload at least one valid document before submitting", 422)
    return {}


def store_evidence(state):
    with session_scope() as s:
        claim = claims.get_claim(s, state["claim_id"])
        claims.set_status(claim, "PROCESSING")
        count = len(claims.stored_documents(s, claim.id))
        audit.record(s, category="workflow", claim_id=claim.id,
                     summary=f"Started reading {count} documents", after="Processing")
    return {}


def classify_documents(state):
    """Read and type every stored file. One unreadable file must not stop the claim."""
    claim_id = state["claim_id"]
    docintel.clear_cache()
    with session_scope() as s:
        file_ids = [d.id for d in claims.stored_documents(s, claim_id)]
    categories = {}
    for file_id in file_ids:
        try:
            tools.call(tools.ocr_extract, claim_id, file_id=file_id)
            reading = tools.call(tools.classify_document, claim_id, file_id=file_id)
        except Exception as error:
            with session_scope() as s:
                claims.record_unreadable(s, file_id, error)
            continue
        with session_scope() as s:
            claims.record_reading(s, file_id, reading)
        categories[file_id] = reading["category"]
    return {"categories": categories}


def extract_fields(state):
    claim_id = state["claim_id"]
    candidates = []
    for file_id, category in state["categories"].items():
        found = tools.call(tools.extract_document_fields, claim_id, file_id=file_id)
        candidates += [{**item, "file_id": file_id, "category": category} for item in found]
    if state["categories"]:
        return {"candidates": candidates, "readable": True}
    with session_scope() as s:
        claims.request_evidence(s, claim_id)
    return {"candidates": [], "readable": False}


def assemble_claim_draft(state):
    known = {f["name"] for f in tools.call(tools.get_claim_schema, state["claim_id"])}
    with session_scope() as s:
        claims.assemble_draft(s, state["claim_id"], [c for c in state["candidates"] if c["name"] in known])
    return {}


def human_verification(state):
    answer = interrupt({"task": "VERIFY_CLAIM_FIELDS", "claim_id": state["claim_id"]})
    with session_scope() as s:
        claim = claims.get_claim(s, state["claim_id"])
        actor = s.get(User, answer["actor_id"])
        values = {}
        if answer["action"] == "return":
            claims.set_status(claim, "RETURNED_BY_VERIFIER")
            claim.return_reason = answer["reason"]
            audit.record(s, category="verification", claim_id=claim.id, actor=actor,
                         summary=f"Returned claim: {answer['reason']}", reason=answer["reason"],
                         after="Returned by verifier")
            notify(s, f"{claim.id} needs more evidence: {answer['reason']}", claim.id,
                   user_id=claim.created_by)
        elif answer["action"] == "reprocess":
            audit.record(s, category="verification", claim_id=claim.id, actor=actor,
                         summary="Asked for the documents to be read again")
        elif answer["action"] == "submit":
            verification.ensure_ready_to_submit(s, claim)
            claims.set_status(claim, "VERIFIED")
            audit.record(s, category="verification", claim_id=claim.id, actor=actor,
                         summary="Submitted claim for approval", after="Verified")
            values = verification.verified_values(s, claim)
    return {"action": answer["action"], "values": values}


def field_action(state):
    interrupt({"task": "PROVIDE_EVIDENCE", "claim_id": state["claim_id"]})
    return {}


def claims_check(state):
    with session_scope() as s:
        claims.set_status(claims.get_claim(s, state["claim_id"]), "CHECK_IN_PROGRESS")
    return {}


def policy_coverage_check(state):
    number = state["values"].get("policy_number", "")
    return {"policy": tools.call(tools.get_policy_details, state["claim_id"], policy_number=number)}


def evidence_check(state):
    with session_scope() as s:
        categories = sorted({d.category for d in claims.stored_documents(s, state["claim_id"])})
        audit.record(s, category="tool", claim_id=state["claim_id"],
                     summary="Listed evidence categories", details={"categories": categories})
    return {}


def duplicate_check(state):
    return {"duplicates": tools.call(tools.check_duplicate_claim, state["claim_id"],
                                     claim_id=state["claim_id"], values=state["values"])}


def amount_calculation(state):
    claim_id = state["claim_id"]
    with session_scope() as s:
        config = claims.active_rules(s).config
    amount = tools.call(tools.calculate_claim_amount, claim_id,
                        **rules.amount_inputs(state["values"], state["policy"], config))
    outcome = tools.call(tools.run_claim_rules, claim_id, claim_id=claim_id, values=state["values"],
                         policy=state["policy"], duplicates=state["duplicates"])
    return {"outcome": {**outcome, "assessed": amount["assessed"], "breakdown": amount["lines"]}}


def assessment_summary(state):
    tools.call(tools.create_assessment, state["claim_id"], claim_id=state["claim_id"],
               values=state["values"], outcome=state["outcome"])
    return {}


_QUEUE_ROLES = {"specialist": "assessor", "manager": "manager", "delegated": "assessor"}


def _queue(queue: str):
    def node(state):
        claim_id = state["claim_id"]
        tools.call(tools.route_claim, claim_id, claim_id=claim_id, queue=queue)
        tools.call(tools.send_notification, claim_id, claim_id=claim_id, role=_QUEUE_ROLES[queue],
                   message=f"{claim_id} is waiting for you")
        return {}
    return node


def _gate(task: str):
    def node(state):
        answer = interrupt({"task": task, "claim_id": state["claim_id"]})
        with tools.acting_as(answer["actor_id"]):
            tools.call(tools.manager_decision, state["claim_id"], claim_id=state["claim_id"],
                       decision=answer["action"], reason=answer["reason"])
        return {"action": answer["action"]}
    return node


def close_claim(state):
    with session_scope() as s:
        audit.record(s, category="workflow", claim_id=state["claim_id"], summary="Closed claim workflow")
    return {}


def route_by_amount(state):
    return "queue_manager" if state["outcome"]["needs_manager"] else "queue_delegated"


def route_after_checks(state):
    return "queue_specialist" if state["outcome"]["needs_specialist"] else route_by_amount(state)


def after_verification(state):
    return {"submit": "claims_check", "return": "field_action",
            "reprocess": "classify_documents"}[state["action"]]


def after_extraction(state):
    return "assemble_claim_draft" if state["readable"] else "field_action"


def after_specialist(state):
    """Checks may have been re-run during review, so route on the latest assessment."""
    if state["action"] == "return":
        return "human_verification"
    with session_scope() as s:
        limit = next(r for r in checks.latest_assessment(s, state["claim_id"]).results if r["id"] == "R-LIM")
    return "queue_manager" if limit["outcome"] == "manager" else "queue_delegated"


def after_decision(state):
    return "human_verification" if state["action"] == "return" else "close_claim"


def build_graph(checkpointer):
    g = StateGraph(ClaimWorkflowState)
    linear = [validate_intake, store_evidence, classify_documents, extract_fields, assemble_claim_draft]
    checking = [claims_check, policy_coverage_check, evidence_check, duplicate_check,
                amount_calculation, assessment_summary]
    for fn in (*linear, *checking, human_verification, field_action, close_claim):
        g.add_node(fn.__name__, fn)
    for queue in ("specialist", "manager", "delegated"):
        g.add_node(f"queue_{queue}", _queue(queue))
    g.add_node("specialist_review", _gate("SPECIALIST_REVIEW"))
    g.add_node("manager_approval", _gate("MANAGER_DECISION"))
    g.add_node("delegated_authority", _gate("DELEGATED_DECISION"))

    g.add_edge(START, "validate_intake")
    for chain in (linear[:-1], checking):
        for first, second in zip(chain, chain[1:]):
            g.add_edge(first.__name__, second.__name__)
    g.add_conditional_edges("extract_fields", after_extraction, ["assemble_claim_draft", "field_action"])
    g.add_edge("assemble_claim_draft", "human_verification")
    g.add_conditional_edges("human_verification", after_verification,
                            ["claims_check", "field_action", "classify_documents"])
    g.add_edge("field_action", "store_evidence")
    g.add_conditional_edges("assessment_summary", route_after_checks,
                            ["queue_specialist", "queue_manager", "queue_delegated"])
    g.add_edge("queue_specialist", "specialist_review")
    g.add_edge("queue_manager", "manager_approval")
    g.add_edge("queue_delegated", "delegated_authority")
    g.add_conditional_edges("specialist_review", after_specialist,
                            ["human_verification", "queue_manager", "queue_delegated"])
    for gate in ("manager_approval", "delegated_authority"):
        g.add_conditional_edges(gate, after_decision, ["human_verification", "close_claim"])
    g.add_edge("close_claim", END)
    return g.compile(checkpointer=checkpointer)


_connection = sqlite3.connect(DATA_DIR / "workflow.db", check_same_thread=False)
workflow = build_graph(SqliteSaver(_connection))
_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)


def _config(claim_id: str) -> dict:
    return {"configurable": {"thread_id": f"{TENANT}:{claim_id}"}}


def waiting_at(claim_id: str) -> tuple:
    return workflow.get_state(_config(claim_id)).next


def forget(claim_id: str) -> None:
    """Drop the saved workflow state, which holds extracted values."""
    with _locks[claim_id]:
        workflow.checkpointer.delete_thread(f"{TENANT}:{claim_id}")


def start(claim_id: str) -> None:
    """Run a new workflow, or continue one that failed part-way. Never starts a second copy."""
    with _locks[claim_id]:
        snapshot = workflow.get_state(_config(claim_id))
        if not snapshot.values:
            workflow.invoke({"claim_id": claim_id}, _config(claim_id))
        elif any(task.interrupts for task in snapshot.tasks):
            return
        elif snapshot.next:
            workflow.invoke(None, _config(claim_id))


def resume(claim_id: str, node: str, payload: dict) -> None:
    with _locks[claim_id]:
        if node not in waiting_at(claim_id):
            raise DomainError("The claim has moved on. Reload and try again", 409)
        workflow.invoke(Command(resume=payload), _config(claim_id))
