"""Record what each model call cost. Uses its own short transaction.

Call it before the caller has written anything, so SQLite's single write lock is free.
"""
from ..db import session_scope
from ..models import AiUsage


def record(purpose: str, input_tokens: int, output_tokens: int, claim_id: str = "") -> None:
    with session_scope() as session:
        session.add(AiUsage(purpose=purpose, claim_id=claim_id,
                            input_tokens=input_tokens, output_tokens=output_tokens))
