# ATLAS — Agent State Definition
# Phase: 2+ (Extended for Multi-Step LLM & JARVIS Orchestration)
# Role: Defines the TypedDict state structure passed through all LangGraph nodes
# Depends on: typing

from typing import TypedDict, Literal, Optional, Any, List, Dict


class AgentState(TypedDict):
    messages: List[Dict[str, Any]]
    plan: Optional[List[str]]
    current_tool_call: Optional[Dict[str, Any]]
    retry_count: int
    last_error: Optional[Dict[str, Any]]
    gate_result: Optional[Dict[str, Any]]
    user_approval: Optional[Literal["approved", "denied"]]
    current_draft: Optional[Dict[str, Any]]
    step_count: Optional[int]
    final_response: Optional[str]
    plan_mode: Optional[str]
    tools_used: Optional[List[str]]
    tool_outputs: Optional[List[Dict[str, Any]]]
    llm_meta: Optional[Dict[str, Any]]
    llm_mode_override: Optional[str]
