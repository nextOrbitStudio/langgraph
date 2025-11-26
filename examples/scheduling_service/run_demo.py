"""Demonstration driver for the scheduling workflow graph.

It simulates the admin setup, per-recipient responses, and admin
finalization steps without any external email provider. Generated Excel
files are stored under ``output/``.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pprint import pprint
from typing import List

from scheduler_graph import (
    Recipient,
    RecipientSelection,
    Slot,
    build_scheduler,
)


def seed_recipients() -> List[Recipient]:
    return [
        Recipient(id="r1", name="Alex Kim", email="alex@example.com"),
        Recipient(id="r2", name="Dana Lee", email="dana@example.com"),
        Recipient(id="r3", name="Chris Park", email="chris@example.com"),
    ]


def seed_slots() -> List[Slot]:
    base = datetime(2024, 7, 1, 9, 0)
    return [
        Slot(id="s1", start_at=base, end_at=base + timedelta(hours=1)),
        Slot(id="s2", start_at=base + timedelta(hours=2), end_at=base + timedelta(hours=3)),
        Slot(id="s3", start_at=base + timedelta(hours=4), end_at=base + timedelta(hours=5)),
    ]


def simulate_responses() -> List[RecipientSelection]:
    return [
        RecipientSelection(recipient_id="r1", slot_ids=["s1", "s2"], note="Prefer early"),
        RecipientSelection(recipient_id="r2", slot_ids=["s2", "s3"]),
        RecipientSelection(recipient_id="r3", slot_ids=["s2"]),
    ]


def main():
    graph, _ = build_scheduler()
    config = {"configurable": {"thread_id": "demo-run"}}

    recipients = seed_recipients()
    slots = seed_slots()
    print("\n1) Bootstrapping run and generating invite workbook...\n")
    graph.invoke({"recipients": recipients, "slots": slots}, config=config)
    state = graph.get_state(config).values
    pprint({"invite_sheet": state["invite_sheet"], "links": state["links"]})

    print("\n2) Simulating recipient selections as they arrive...\n")
    for selection in simulate_responses():
        graph.invoke({"latest_response": selection}, config=config)
        state = graph.get_state(config).values
        pprint({
            "last_recipient": selection.recipient_id,
            "responses": state["responses"],
            "notifications": state["notifications"][-1],
        })

    print("\n3) Finalizing and exporting the overlapping schedule...\n")
    if state.get("final_sheet") is None:
        graph.invoke({"force_finalize": True}, config=config)
        state = graph.get_state(config).values
    pprint({
        "final_slot": getattr(state.get("final_schedule"), "slot_id", None),
        "participants": getattr(state.get("final_schedule"), "participant_ids", []),
        "final_sheet": state.get("final_sheet"),
        "notifications": state.get("notifications"),
    })


if __name__ == "__main__":
    main()
