"""LangGraph pricing pipeline — compile and return the StateGraph."""

from __future__ import annotations

from langgraph.graph import END, StateGraph

from multi_agent.nodes.bloomberg_ingestion import bloomberg_ingestion_node
from multi_agent.nodes.builder import builder_node
from multi_agent.nodes.confirmation import confirmation_node
from multi_agent.nodes.library_check import library_check_node
from multi_agent.nodes.market_data import market_data_node
from multi_agent.nodes.parser import parser_node
from multi_agent.nodes.pricer import pricer_node
from multi_agent.nodes.reporter import reporter_node
from multi_agent.state import PricingState


def route_after_confirmation(state: PricingState) -> str:
    return "error" if state.get("error") else "library_check"


def route_after_library_check(state: PricingState) -> str:
    return "builder" if state.get("missing_models") else "pricer"


def route_after_builder(state: PricingState) -> str:
    if state.get("error"):
        return "error"
    if state.get("missing_models"):
        return "library_check"
    return "pricer"


def build_graph(db_path: str = "pricing_jobs.db"):
    """Compile and return the pricing StateGraph.

    Args:
        db_path: SQLite file for job checkpointing.
                 Pass ':memory:' for in-process testing.
                 Swap to PostgresSaver for Phase 3 (one-line change here).
    """
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver

    graph = StateGraph(PricingState)

    graph.add_node("parser",               parser_node)
    graph.add_node("market_data",          market_data_node)
    graph.add_node("bloomberg_ingestion",  bloomberg_ingestion_node)
    graph.add_node("confirmation",         confirmation_node)
    graph.add_node("library_check",        library_check_node)
    graph.add_node("builder",              builder_node)
    graph.add_node("pricer",               pricer_node)
    graph.add_node("reporter",             reporter_node)

    graph.set_entry_point("parser")
    graph.add_edge("parser",              "market_data")
    graph.add_edge("market_data",         "bloomberg_ingestion")
    graph.add_edge("bloomberg_ingestion", "confirmation")

    graph.add_conditional_edges(
        "confirmation",
        route_after_confirmation,
        {"library_check": "library_check", "error": END},
    )
    graph.add_conditional_edges(
        "library_check",
        route_after_library_check,
        {"builder": "builder", "pricer": "pricer"},
    )
    graph.add_conditional_edges(
        "builder",
        route_after_builder,
        {"library_check": "library_check", "pricer": "pricer", "error": END},
    )

    graph.add_edge("pricer",   "reporter")
    graph.add_edge("reporter", END)

    # SqliteSaver.from_conn_string is a context manager in this version of langgraph;
    # we open it directly via sqlite3 to get a non-context-manager instance.
    conn = sqlite3.connect(db_path, check_same_thread=False)
    checkpointer = SqliteSaver(conn)
    return graph.compile(
        checkpointer=checkpointer,
        interrupt_before=["confirmation"],
    )
