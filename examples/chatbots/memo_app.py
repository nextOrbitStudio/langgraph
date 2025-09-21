"""Simple memo application built with LangGraph's prebuilt ReAct agent.

This script wires together the utilities mentioned in the quick explanation:

* an in-memory checkpointer to retain conversation history between invocations
* an in-memory store that keeps long-term memos per user
* two small tools (``add_memo`` and ``find_memos``) that the LLM can call to
  write and read from that store

Usage
-----
1. Install the dependencies::

       pip install -U langgraph langchain-openai

2. Export an API key for the model provider (OpenAI in this example)::

       export OPENAI_API_KEY="sk-..."

3. Run the script::

       python examples/chatbots/memo_app.py

The agent will add a memo during the first turn and then retrieve it during
subsequent turns while reusing the same ``thread_id`` and ``user_id``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_store
from langgraph.prebuilt import create_react_agent
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore


MEMO_NAMESPACE = "memos"


def _get_user_namespace(config: RunnableConfig) -> tuple[str, str]:
    """Return the namespace for the active user, raising if it's missing."""

    configurable = config.get("configurable", {}) if config else {}
    user_id = configurable.get("user_id")
    if not user_id:
        raise ValueError(
            "Missing 'user_id' in config.configurable. Pass it when invoking the agent."
        )
    return user_id, MEMO_NAMESPACE


@tool
def add_memo(text: str, config: RunnableConfig) -> str:
    """Save a memo for the active user."""

    store = get_store()
    user_namespace = _get_user_namespace(config)
    memo_id = str(uuid4())
    store.put(
        user_namespace,
        memo_id,
        {
            "id": memo_id,
            "text": text,
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    return f"Saved memo {memo_id}."


@tool
def find_memos(
    config: RunnableConfig,
    query: str | None = None,
    limit: int = 5,
) -> str:
    """Search the user's memos, optionally filtering by a query string."""

    store = get_store()
    user_namespace = _get_user_namespace(config)
    results = store.search(user_namespace, query=query, limit=limit)
    if not results:
        return "No matching memos found."

    lines: list[str] = []
    for item in results:
        value: dict[str, Any] = item.value
        timestamp = value.get("created_at")
        text = value.get("text", "")
        label = f"[{item.key}] {text}".strip()
        if timestamp:
            label = f"{label} (saved at {timestamp})"
        lines.append(label)
    return "\n".join(lines)


def build_agent() -> tuple[Any, BaseStore]:
    """Create the memo agent and its backing store."""

    model = ChatOpenAI(model="gpt-4o-mini", temperature=0)
    store = InMemoryStore()
    checkpointer = InMemorySaver()
    agent = create_react_agent(
        model,
        tools=[add_memo, find_memos],
        store=store,
        checkpointer=checkpointer,
        prompt=(
            "You are a helpful memo assistant. "
            "When the user wants to remember something, call the add_memo tool. "
            "When the user asks to recall or list memos, call the find_memos tool."
        ),
    )
    return agent, store


def main() -> None:
    agent, store = build_agent()
    config = {"configurable": {"thread_id": "memo-thread", "user_id": "user-123"}}

    response = agent.invoke(
        {"messages": [{"role": "user", "content": "내일 아침에 우유 사라고 기억해줘"}]},
        config=config,
    )
    print(response["messages"][-1].content)

    response = agent.invoke(
        {"messages": [{"role": "user", "content": "방금 저장한 메모를 보여줘"}]},
        config=config,
    )
    print(response["messages"][-1].content)

    # Show that the memo was actually saved in the store for posterity.
    namespace = (config["configurable"]["user_id"], MEMO_NAMESPACE)
    stored_items = store.search(namespace)
    print("\nStored memos:")
    for item in stored_items:
        print(item.dict())


if __name__ == "__main__":
    main()
