"""LangGraph-powered scheduling workflow example.

This module implements the end-to-end workflow described in the
"web-based scheduling service" plan:

1. Admin creates recipients and slots.
2. Per-recipient links are generated.
3. An invite Excel workbook is produced.
4. (External email sending not handled here.)
5. Recipients submit their availability via their links.
6. The workflow notifies the admin when everyone has replied.
7. Admin can review and finalize the overlapping slot.
8. Final schedule is exported to Excel.

The graph is stateful: subsequent invocations reuse the same thread_id so
recipient submissions and admin actions accumulate.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Dict, List, Optional, TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.constants import END, START
from langgraph.graph import StateGraph
from openpyxl import Workbook

OUTPUT_DIR = Path(__file__).parent / "output"


@dataclass
class Recipient:
    """Data container for invitees."""

    id: str
    name: str
    email: str
    link: Optional[str] = None


@dataclass
class Slot:
    """Represents a single schedulable slot."""

    id: str
    start_at: datetime
    end_at: datetime

    def label(self) -> str:
        return f"{self.start_at.isoformat()} → {self.end_at.isoformat()}"


@dataclass
class RecipientSelection:
    """Single recipient's selection payload."""

    recipient_id: str
    slot_ids: List[str]
    note: Optional[str] = None


@dataclass
class FinalSchedule:
    """Finalized scheduling decision."""

    slot_id: str
    participant_ids: List[str]


# --- State helpers -------------------------------------------------------


def merge_dict(left: Dict[str, List[str]], right: Dict[str, List[str]]):
    merged = dict(left)
    merged.update(right)
    return merged


def merge_list(left: List[str], right: List[str]):
    return [*left, *right]


def keep_latest_list(left: List[str], right: List[str]):
    return right or left


def overwrite(_: Optional[RecipientSelection], right: Optional[RecipientSelection]):
    return right


def overwrite_bool(_: bool, right: bool):
    return right


def overwrite_final(_: Optional[FinalSchedule], right: Optional[FinalSchedule]):
    return right


def keep_existing_str(left: Optional[str], right: Optional[str]):
    return right or left


class SchedulerState(TypedDict):
    """State container for the scheduler graph.

    Keys
    ----
    recipients: List[Recipient]
    slots: List[Slot]
    links: Dict[str, str]
    responses: Dict[str, List[str]]
    notifications: List[str]
    invite_sheet: Optional[str]
    final_sheet: Optional[str]
    latest_response: Optional[RecipientSelection]
    force_finalize: bool
    links_ready: bool
    final_schedule: Optional[FinalSchedule]
    """

    recipients: List[Recipient]
    slots: List[Slot]
    links: Annotated[Dict[str, str], merge_dict]
    responses: Annotated[Dict[str, List[str]], merge_dict]
    notifications: Annotated[List[str], keep_latest_list]
    invite_sheet: Annotated[Optional[str], keep_existing_str]
    final_sheet: Annotated[Optional[str], keep_existing_str]
    latest_response: Annotated[Optional[RecipientSelection], overwrite]
    force_finalize: Annotated[bool, overwrite_bool]
    links_ready: Annotated[bool, overwrite_bool]
    final_schedule: Annotated[Optional[FinalSchedule], overwrite_final]


# --- Core nodes ----------------------------------------------------------


def bootstrap(state: SchedulerState) -> SchedulerState:
    """Ensure default keys exist for the run."""

    defaults: SchedulerState = {
        "links": {},
        "responses": {},
        "notifications": [],
        "invite_sheet": None,
        "final_sheet": None,
        "latest_response": None,
        "force_finalize": False,
        "links_ready": False,
        "final_schedule": None,
    }
    merged = {**defaults, **state}
    return merged  # type: ignore[return-value]


def generate_links(state: SchedulerState) -> SchedulerState:
    """Generate per-recipient links and the invite workbook."""

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    links = dict(state["links"])
    for recipient in state["recipients"]:
        if recipient.link is None:
            token = uuid4().hex
            recipient.link = f"https://scheduler.local/respond?token={token}"
        links[recipient.id] = recipient.link

    invite_path = OUTPUT_DIR / f"invites_{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}.xlsx"
    _write_invite_sheet(invite_path, state["recipients"], state["slots"], links)

    return {
        "links": links,
        "invite_sheet": str(invite_path),
        "links_ready": True,
        "notifications": [
            *state["notifications"],
            "Invite sheet generated; ready for external email dispatch.",
        ],
    }


def record_response(state: SchedulerState) -> SchedulerState:
    """Persist the latest recipient selection into the shared state."""

    latest = state.get("latest_response")
    if latest is None:
        return {}

    updated_responses = dict(state["responses"])
    updated_responses[latest.recipient_id] = latest.slot_ids

    notifications = list(state["notifications"])
    if len(updated_responses) == len(state["recipients"]):
        notifications.append("All recipients have responded. Admin review required.")
    else:
        remaining = len(state["recipients"]) - len(updated_responses)
        notifications.append(
            f"Recorded response for {latest.recipient_id}; {remaining} pending."
        )

    return {"responses": updated_responses, "latest_response": None, "notifications": notifications}


def finalize_schedule(state: SchedulerState) -> SchedulerState:
    """Select the best overlapping slot and export the final workbook."""

    chosen_slot = _choose_slot(state["slots"], state["responses"])
    if chosen_slot is None:
        return {"notifications": [*state["notifications"], "Cannot finalize without responses." ]}

    participant_ids = [rid for rid, slots in state["responses"].items() if chosen_slot in slots]
    final_schedule = FinalSchedule(slot_id=chosen_slot, participant_ids=participant_ids)

    final_path = OUTPUT_DIR / f"final_{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}.xlsx"
    _write_final_sheet(final_path, state["slots"], state["responses"], chosen_slot)

    return {
        "final_schedule": final_schedule,
        "final_sheet": str(final_path),
        "notifications": [*state["notifications"], f"Finalized slot {chosen_slot} and exported summary."],
    }


# --- Routing -------------------------------------------------------------


def router(state: SchedulerState):
    """Decide the next step based on the current state."""

    if not state.get("links_ready"):
        return "generate_links"

    if state.get("latest_response") is not None:
        return "record_response"

    everyone_replied = len(state["responses"]) == len(state["recipients"])
    if state.get("force_finalize") or everyone_replied:
        return "finalize_schedule"

    return END


# --- Graph creation ------------------------------------------------------


def build_scheduler() -> tuple:
    """Compile the scheduling graph with an in-memory checkpointer."""

    workflow = StateGraph(SchedulerState)
    workflow.add_node("bootstrap", bootstrap)
    workflow.add_node("generate_links", generate_links)
    workflow.add_node("record_response", record_response)
    workflow.add_node("finalize_schedule", finalize_schedule)

    workflow.add_edge(START, "bootstrap")
    workflow.add_conditional_edges("bootstrap", router)
    workflow.add_edge("generate_links", "bootstrap")
    workflow.add_edge("record_response", "bootstrap")
    workflow.add_edge("finalize_schedule", END)

    memory = MemorySaver()
    app = workflow.compile(checkpointer=memory)
    return app, memory


# --- Excel helpers -------------------------------------------------------


def _write_invite_sheet(path: Path, recipients: List[Recipient], slots: List[Slot], links: Dict[str, str]):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Invites"
    sheet.append(["recipient_id", "name", "email", "link", "slot_count"])
    for recipient in recipients:
        sheet.append(
            [
                recipient.id,
                recipient.name,
                recipient.email,
                links.get(recipient.id, ""),
                len(slots),
            ]
        )

    sheet2 = workbook.create_sheet("Slots")
    sheet2.append(["slot_id", "start_at", "end_at", "label"])
    for slot in slots:
        sheet2.append([slot.id, slot.start_at.isoformat(), slot.end_at.isoformat(), slot.label()])

    workbook.save(path)


def _write_final_sheet(path: Path, slots: List[Slot], responses: Dict[str, List[str]], chosen_slot: str):
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    summary.append(["slot_id", "start_at", "end_at", "votes", "chosen"])

    slot_lookup = {slot.id: slot for slot in slots}
    tally = Counter(slot_id for slots in responses.values() for slot_id in slots)
    for slot_id, slot in slot_lookup.items():
        summary.append(
            [
                slot_id,
                slot.start_at.isoformat(),
                slot.end_at.isoformat(),
                tally.get(slot_id, 0),
                "yes" if slot_id == chosen_slot else "",
            ]
        )

    detail = workbook.create_sheet("Responses")
    detail.append(["recipient_id", "slot_ids"])
    for rid, slot_ids in responses.items():
        detail.append([rid, ", ".join(slot_ids)])

    workbook.save(path)


def _choose_slot(slots: List[Slot], responses: Dict[str, List[str]]) -> Optional[str]:
    """Choose the slot with most overlap; tie-break by earliest start."""

    if not responses:
        return None

    tally = Counter(slot_id for slot_ids in responses.values() for slot_id in slot_ids)
    if not tally:
        return None

    slot_lookup = {slot.id: slot for slot in slots}
    winning_votes = max(tally.values())
    candidate_ids = [slot_id for slot_id, votes in tally.items() if votes == winning_votes]

    return min(candidate_ids, key=lambda slot_id: slot_lookup.get(slot_id).start_at)


__all__ = [
    "Recipient",
    "Slot",
    "RecipientSelection",
    "SchedulerState",
    "FinalSchedule",
    "build_scheduler",
]
