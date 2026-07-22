"""
Warehouse AI Agent
------------------
A small agent that sits on top of the scan server's REST API and:
  1. Answers natural-language questions about warehouse scan data
     ("how many packages were scanned in the last hour?", "any duplicates?")
  2. Runs simple anomaly checks (duplicate scans, missing expected packages,
     stale inventory) and can be scheduled to run periodically.

It uses the Anthropic API with tool use: Claude decides which data-fetching
function to call based on the question, we execute it against the local
server, and feed the result back for a final natural-language answer.

Run:
    pip install -r requirements.txt
    export ANTHROPIC_API_KEY=sk-...
    python ai_agent.py "How many unique packages have we scanned today?"
"""

import sys
import os
import json
import requests
import anthropic

SERVER_URL = os.environ.get("WAREHOUSE_SERVER_URL", "http://localhost:5000")
MODEL = "claude-sonnet-4-6"

client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from env


# ---------- Tools the agent can call against the scan server ----------

def get_recent_scans(limit: int = 50):
    r = requests.get(f"{SERVER_URL}/scans", params={"limit": limit}, timeout=10)
    r.raise_for_status()
    return r.json()


def get_scan_history(code_data: str):
    r = requests.get(f"{SERVER_URL}/scans/{code_data}", timeout=10)
    r.raise_for_status()
    return r.json()


def get_stats():
    r = requests.get(f"{SERVER_URL}/stats", timeout=10)
    r.raise_for_status()
    return r.json()


TOOLS = [
    {
        "name": "get_recent_scans",
        "description": "Get the most recent barcode/QR scans recorded by the warehouse drone(s).",
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "How many recent scans to fetch"}
            },
        },
    },
    {
        "name": "get_scan_history",
        "description": "Get every recorded scan for one specific package code, to check for duplicates or repeated sightings.",
        "input_schema": {
            "type": "object",
            "properties": {
                "code_data": {"type": "string", "description": "The decoded barcode/QR value"}
            },
            "required": ["code_data"],
        },
    },
    {
        "name": "get_stats",
        "description": "Get summary counts: total scans, unique packages, last scan time.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

TOOL_FUNCS = {
    "get_recent_scans": lambda i: get_recent_scans(**i),
    "get_scan_history": lambda i: get_scan_history(**i),
    "get_stats": lambda i: get_stats(**i),
}

SYSTEM_PROMPT = (
    "You are a warehouse operations assistant. You answer questions about "
    "package scans collected by a scanning drone using the tools provided. "
    "Be concise and concrete: give numbers, package codes, and timestamps "
    "when relevant. If data looks anomalous (e.g. a code scanned many times "
    "in a short window, which may mean the drone re-scanned the same "
    "package, or a code that hasn't moved in a long time), point it out."
)


def ask_agent(question: str) -> str:
    messages = [{"role": "user", "content": question}]

    while True:
        response = client.messages.create(
            model=MODEL,
            max_tokens=1024,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
        )

        if response.stop_reason != "tool_use":
            # Final answer
            return "".join(
                block.text for block in response.content if block.type == "text"
            )

        # Execute every tool call the model asked for, then continue the loop
        messages.append({"role": "assistant", "content": response.content})
        tool_results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            func = TOOL_FUNCS.get(block.name)
            try:
                result = func(block.input) if func else {"error": "unknown tool"}
            except Exception as e:  # network errors, bad args, etc.
                result = {"error": str(e)}
            tool_results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": json.dumps(result),
            })
        messages.append({"role": "user", "content": tool_results})


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "Give me a quick summary of today's scanning activity."
    print(ask_agent(q))
