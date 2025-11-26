# Scheduling service workflow (LangGraph example)

This example implements the plan for a web-based scheduling assistant:

1. Admin registers recipients and time slots.
2. The system generates per-recipient links.
3. An Excel workbook is produced for the admin to email externally.
4. (Email delivery is out of scope.)
5. Recipients submit availability via their links.
6. Admin is notified once everyone replies.
7. Admin reviews overlapping availability and finalizes a slot.
8. A final Excel workbook is generated with the decision.

The implementation uses a stateful LangGraph workflow so that recipient
submissions and admin actions accumulate over time. Excel files are
written to `examples/scheduling_service/output/`.

## Setup

```bash
cd examples/scheduling_service
pip install -r requirements.txt
```

> The requirements file installs LangGraph from the local monorepo so you
> can run the example without publishing packages.

## Running the demo

```bash
python run_demo.py
```

The script will:

- Generate an invite workbook containing recipients, their unique links,
  and slot metadata (step 3 of the plan).
- Simulate three recipients selecting their availability via
  `latest_response` updates (steps 5–6).
- Finalize the optimal overlapping slot and export a final Excel summary
  (steps 7–9).

Both the invite and final workbooks are saved under the `output/`
folder with timestamps in their filenames.

## Integrating into a web service

- Replace the `simulate_responses()` helper with actual HTTP handlers
  that collect recipient selections using their per-recipient links.
- Wire `graph.invoke({"latest_response": ...})` into those handlers to
  persist each submission into the shared run state.
- Trigger `graph.invoke({"force_finalize": True})` from an admin
  endpoint once review is complete, or rely on the built-in
  completion check when all recipients have responded.
