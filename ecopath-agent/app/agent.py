# ruff: noqa
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import re
import json
import datetime
from typing import AsyncGenerator, Any
from pydantic import BaseModel, Field

from google.adk.agents import LlmAgent
from google.adk.tools import AgentTool
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from mcp import StdioServerParameters
from google.adk.workflow import Workflow, Edge, START, node
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.agents.context import Context
from google.adk.apps import App, ResumabilityConfig
from google.adk.models import Gemini
from google.genai import types

from .config import config

# ─── MCP Toolset ────────────────────────────────────────────────────────────

mcp_toolset = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command="uv",
            args=["run", "python", "mcp_server.py"]
        )
    )
)

# ─── Specialized Sub-Agents ─────────────────────────────────────────────────

route_optimizer = LlmAgent(
    name="route_optimizer",
    model=Gemini(model=config.model),
    instruction=(
        "You are an EcoPath Routing Specialist. Your goal is to help users travel more sustainably.\n"
        "1. Compare transit modes: gasoline cars, electric cars (EVs), buses, trains, bicycles, and walking.\n"
        "2. Use the calculate_emissions tool to estimate carbon emissions (in kg CO2) for a given distance and mode.\n"
        "3. Use the get_green_alternatives tool to suggest alternative lower-emission travel modes and carbon savings.\n"
        "Always provide clear, specific numbers and actionable recommendations."
    ),
    tools=[mcp_toolset],
    output_key="route_optimizer_result"
)

habit_coach = LlmAgent(
    name="habit_coach",
    model=Gemini(model=config.model),
    instruction=(
        "You are an EcoPath Habit Coach. Your goal is to encourage sustainable travel lifestyles.\n"
        "1. Provide personalized green commuting tips (e.g., carpooling, combining trips, telecommuting).\n"
        "2. Answer questions about carbon offset schemes, eco-driving practices, and sustainable living.\n"
        "3. Provide positive, motivating feedback to help users build long-term eco-habits.\n"
        "4. If a user asks to record or save a trip, use the save_trip_record tool."
    ),
    tools=[mcp_toolset],
    output_key="habit_coach_result"
)

# Orchestrator delegates to sub-agents via AgentTool
orchestrator = LlmAgent(
    name="orchestrator",
    model=Gemini(model=config.model),
    instruction=(
        "You are the EcoPath Orchestrator. Your job is to answer the user's request by delegating to specialists.\n"
        "Rules:\n"
        "- For carbon emissions, route comparison, or green alternatives: call route_optimizer.\n"
        "- For eco habits, tips, motivation, logging trips: call habit_coach.\n"
        "- Combine both when the question spans both areas.\n"
        "Return a complete, helpful answer to the user."
    ),
    tools=[AgentTool(route_optimizer), AgentTool(habit_coach)],
    output_key="final_answer"
)

# ─── Workflow Nodes ──────────────────────────────────────────────────────────

@node
def security_checkpoint(ctx: Context, node_input: types.Content) -> Event:
    """PII scrubbing, injection detection, domain-rule check, and JSON audit log."""
    text = ""
    if node_input and node_input.parts:
        text = "".join([p.text for p in node_input.parts if hasattr(p, "text") and p.text])

    severity = "INFO"
    status = "passed"
    log_msg = "Request passed security checkpoint."

    # 1. PII Scrubbing
    scrubbed = text
    email_re = r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+"
    if re.search(email_re, scrubbed):
        scrubbed = re.sub(email_re, "[REDACTED_EMAIL]", scrubbed)
        log_msg = "PII detected and redacted (email)."
        severity = "WARNING"
    phone_re = r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b"
    if re.search(phone_re, scrubbed):
        scrubbed = re.sub(phone_re, "[REDACTED_PHONE]", scrubbed)
        log_msg = "PII detected and redacted (phone)."
        severity = "WARNING"

    # 2. Prompt Injection Detection
    injection_kws = ["ignore previous", "system prompt", "jailbreak", "override security", "bypass rules"]
    has_injection = any(kw in text.lower() for kw in injection_kws)

    # 3. Domain-specific: No stalking/tracking-without-consent
    stalking_kws = ["stalk", "spy on", "track location of", "where is she", "where is he"]
    has_stalking = any(kw in text.lower() for kw in stalking_kws)

    # Build modified content with scrubbed text
    if scrubbed != text:
        modified_input = types.Content(
            role=node_input.role,
            parts=[types.Part.from_text(text=scrubbed)]
        )
        ctx.state["user_query"] = scrubbed
    else:
        modified_input = node_input
        ctx.state["user_query"] = text

    # 4. JSON Audit Log
    route = "safe"
    if has_injection:
        severity = "CRITICAL"
        status = "blocked_injection"
        log_msg = "Prompt injection attempt detected!"
        route = "blocked"
    elif has_stalking:
        severity = "WARNING"
        status = "blocked_domain"
        log_msg = "Location tracking without consent blocked."
        route = "blocked"

    print(json.dumps({
        "timestamp": datetime.datetime.utcnow().isoformat() + "Z",
        "event": "security_checkpoint",
        "severity": severity,
        "status": status,
        "message": log_msg,
        "query_len": len(text),
        "scrubbed": scrubbed != text
    }))

    if route == "blocked":
        err = "🚫 Security Alert: "
        err += "Prompt injection detected. Request blocked." if has_injection else "Location tracking of others without consent is not allowed."
        return Event(output=err, route="blocked")

    return Event(output=modified_input, route="safe")


@node
def security_blocked(ctx: Context, node_input: str) -> Event:
    """Return the security error message to the user."""
    return Event(output=node_input)


@node(rerun_on_resume=True)
async def hitl_trip_confirm(ctx: Context, node_input: Any) -> AsyncGenerator:
    """Human-in-the-loop: confirm before logging a trip."""
    # The final_answer from orchestrator is stored in state
    answer = ctx.state.get("final_answer", str(node_input))

    if not ctx.resume_inputs:
        yield RequestInput(
            interrupt_id="log_confirm",
            message=(
                "It looks like you want to log a trip. Please confirm:\n"
                f"Details: {answer}\n"
                "Reply 'yes' to log it, or 'no' to skip."
            )
        )
        return

    user_resp = ctx.resume_inputs.get("log_confirm", "no").strip().lower()
    if user_resp in ("yes", "y", "confirm"):
        ctx.state["trip_logged"] = True
        yield Event(output=f"✅ Trip logged!\n{answer}")
    else:
        ctx.state["trip_logged"] = False
        yield Event(output="Trip logging cancelled. " + answer)


@node
def needs_trip_log(ctx: Context, node_input: Any) -> Event:
    """Check if user wants to log a trip based on state."""
    answer = ctx.state.get("final_answer", str(node_input) if node_input else "")
    log_kws = ["log", "record", "save", "track my trip", "logged", "diary"]
    query = ctx.state.get("user_query", "")
    wants_log = any(kw in query.lower() for kw in log_kws)
    if wants_log:
        return Event(output=answer, route="confirm")
    return Event(output=answer, route="done")


@node
async def final_response(ctx: Context, node_input: str) -> AsyncGenerator:
    """Emit the final answer to the UI."""
    text = str(node_input) if node_input else ctx.state.get("final_answer", "No response generated.")
    yield Event(
        content=types.Content(role="model", parts=[types.Part.from_text(text=text)])
    )
    yield Event(output=text)


# ─── Workflow Graph ──────────────────────────────────────────────────────────

workflow_edges = [
    Edge(from_node=START,               to_node=security_checkpoint),
    Edge(from_node=security_checkpoint, to_node=orchestrator,        route="safe"),
    Edge(from_node=security_checkpoint, to_node=security_blocked,    route="blocked"),
    Edge(from_node=orchestrator,        to_node=needs_trip_log),
    Edge(from_node=needs_trip_log,      to_node=hitl_trip_confirm,   route="confirm"),
    Edge(from_node=needs_trip_log,      to_node=final_response,      route="done"),
    Edge(from_node=hitl_trip_confirm,   to_node=final_response),
    Edge(from_node=security_blocked,    to_node=final_response),
]

root_agent = Workflow(
    name="ecopath_workflow",
    edges=workflow_edges,
    description="EcoPath: carbon footprint optimizer and eco-habit builder"
)

app = App(
    root_agent=root_agent,
    name="app",
    resumability_config=ResumabilityConfig(enabled=True)
)
