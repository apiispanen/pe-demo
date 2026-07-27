"""Streamlit front-end.

The UI is built for a client meeting, not for a demo reel. Every claim the
system makes about itself is shown, not asserted: the retrieval plan, the exact
excerpts sent to the model, the assembled prompt, and the LLM call count. A
partner can audit any sentence in the answer back to a filing section in two
clicks, which is the difference between a toy and something an investment
committee will actually rely on.

Run:
    streamlit run app.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from fderag.answer import answer_question  # noqa: E402
from fderag.config import load_settings  # noqa: E402
from fderag.llm import get_client  # noqa: E402
from fderag.retrieval_client import RetrievalError, get_retriever  # noqa: E402

st.set_page_config(page_title="Filing Intelligence", page_icon="📑", layout="wide")

EXAMPLES = [
    "What are the primary risk factors facing Apple, Tesla, and JPMorgan, and how do they compare?",
    "How has NVIDIA's revenue and growth outlook changed over the last two years?",
    "What regulatory risks do the major pharmaceutical companies face, and how are they addressing them?",
    "Which companies flag supply chain concentration as a material risk, and how exposed are they?",
]


@st.cache_resource(show_spinner="Loading index and embedding model…")
def _bootstrap():
    settings = load_settings()
    retriever = get_retriever(settings)
    # Warm the encoder now rather than inside the first question.
    warmup = getattr(retriever, "warmup", None)
    if warmup is not None:
        try:
            warmup()
        except Exception:  # a cold index is reported properly further down
            pass
    return settings, retriever, get_client(settings)


def _sidebar(settings, retriever, client) -> int:
    st.sidebar.title("System")

    st.sidebar.caption("Retrieval arm")
    if settings.retrieval_is_remote:
        st.sidebar.success(f"Remote · {settings.retrieval_url}")
    else:
        st.sidebar.info("Local (in-process)\n\nSet `RETRIEVAL_URL` to use the Modal arm.")

    st.sidebar.caption("Answer model")
    if client.provider.startswith("echo"):
        st.sidebar.warning("No LLM configured — retrieval only.\n\nSet a key in `.env`.")
    else:
        st.sidebar.success(f"{client.provider}\n\n`{client.model}`")

    st.sidebar.divider()
    try:
        facts = retriever.facts()
        st.sidebar.caption("Corpus")
        c1, c2 = st.sidebar.columns(2)
        c1.metric("Filings", facts.get("n_docs", "—"))
        c2.metric("Chunks", facts.get("n_chunks", "—"))
        tickers = facts.get("tickers", {})
        if tickers:
            st.sidebar.write("**Issuers**: " + ", ".join(sorted(tickers)))
        if facts.get("years"):
            st.sidebar.write("**Years**: " + ", ".join(map(str, facts["years"])))
        if facts.get("forms"):
            st.sidebar.write("**Forms**: " + ", ".join(facts["forms"]))
    except (RetrievalError, FileNotFoundError) as exc:
        st.sidebar.error(f"Index unavailable.\n\n{exc}")

    st.sidebar.divider()
    budget = st.sidebar.slider(
        "Retrieval budget (chunks)",
        min_value=6,
        max_value=60,
        value=24,
        step=2,
        help="How many filing excerpts to place in the prompt. More context costs "
        "more tokens and can dilute focus; fewer risks missing evidence.",
    )
    return budget


def _render_answer(result) -> None:
    tabs = st.tabs(
        ["Answer", "Retrieval plan", f"Sources ({result.prompt.n_chunks_included})", "Prompt sent", "Metrics"]
    )

    with tabs[0]:
        st.markdown(result.answer)

    with tabs[1]:
        plan = result.retrieval.plan
        c1, c2, c3 = st.columns(3)
        c1.write("**Companies**: " + (", ".join(plan.tickers) or "whole corpus"))
        c2.write("**Fiscal years**: " + (", ".join(map(str, plan.years)) or "all"))
        c3.write("**Forms**: " + (", ".join(plan.forms) or "all"))
        st.write("**Detected intent**: " + (", ".join(plan.topics) or "—"))
        st.caption(
            "Planning is deterministic Python, not an LLM call — which is why the "
            "one-call budget stays free for the answer."
        )
        st.write("**Decisions**")
        for note in plan.notes:
            st.markdown(f"- {note}")
        if result.retrieval.diagnostics:
            st.write("**Diagnostics**")
            for d in result.retrieval.diagnostics:
                (st.warning if d.startswith("WARNING") else st.markdown)(
                    d if d.startswith("WARNING") else f"- {d}"
                )

    with tabs[2]:
        st.caption(
            "Exactly these excerpts were sent to the model. Nothing else was available to it."
        )
        for i, hit in enumerate(result.retrieval.hits[: result.prompt.n_chunks_included], 1):
            m = hit.chunk.meta
            with st.expander(f"**[S{i}]** {hit.chunk.citation()}  ·  score {hit.score:.4f}"):
                cols = st.columns(4)
                cols[0].caption(f"Ticker\n\n**{m.get('ticker') or '—'}**")
                cols[1].caption(f"Form\n\n**{m.get('form') or '—'}**")
                cols[2].caption(f"Filed\n\n**{m.get('filing_date') or '—'}**")
                cols[3].caption(
                    f"Rank (lex/dense)\n\n**{hit.lexical_rank if hit.lexical_rank is not None else '—'}"
                    f" / {hit.dense_rank if hit.dense_rank is not None else '—'}**"
                )
                st.text(hit.chunk.text)

    with tabs[3]:
        st.caption("The complete payload of the single API request.")
        with st.expander("System prompt"):
            st.code(result.prompt.system, language="markdown")
        with st.expander("User message", expanded=True):
            st.code(result.prompt.user, language="markdown")

    with tabs[4]:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("LLM API calls", result.llm.api_calls, help="The brief allows exactly one.")
        c2.metric("Chunks in prompt", result.prompt.n_chunks_included)
        c3.metric("Prompt tokens (approx)", f"{result.prompt.approx_total_tokens:,}")
        c4.metric("Total latency", f"{result.timings['total']:.1f}s")

        st.write("**Where the time went**")
        st.dataframe(
            {
                "stage": ["retrieval", "prompt build", "llm call", "total"],
                "seconds": [
                    round(result.timings["retrieval"], 2),
                    round(result.timings["prompt_build"], 2),
                    round(result.timings["llm"], 2),
                    round(result.timings["total"], 2),
                ],
            },
            hide_index=True,
            use_container_width=True,
        )
        if result.llm.input_tokens:
            st.write(
                f"**Reported usage** — input {result.llm.input_tokens:,} tokens, "
                f"output {result.llm.output_tokens:,} tokens "
                f"({result.llm.provider} / {result.llm.model})"
            )
        if result.prompt.n_chunks_dropped:
            st.info(
                f"{result.prompt.n_chunks_dropped} retrieved chunk(s) were dropped to stay "
                "inside the context budget."
            )
        if result.llm.truncated:
            st.warning(
                "**The answer was cut off at the output token limit.** The trailing "
                "sections (usually *Gaps and caveats* and *Sources*) are missing — this "
                "is a budget limit, not the model ignoring the format. Raise `max_tokens` "
                "or lower the retrieval budget."
            )


def main() -> None:
    settings, retriever, client = _bootstrap()

    st.title("📑 Filing Intelligence")
    st.caption(
        "Ask a business question about SEC filings. Answers are grounded in retrieved "
        "filing text and produced in a single LLM call."
    )

    budget = _sidebar(settings, retriever, client)

    if "question" not in st.session_state:
        st.session_state.question = EXAMPLES[0]

    st.write("**Try one of these**")
    cols = st.columns(len(EXAMPLES))
    for col, ex in zip(cols, EXAMPLES):
        label = ex if len(ex) < 46 else ex[:43] + "…"
        if col.button(label, help=ex, use_container_width=True):
            st.session_state.question = ex

    question = st.text_area(
        "Business question",
        key="question",
        height=90,
        placeholder="e.g. Which companies flag export controls as a material risk?",
    )

    if not st.button("Ask", type="primary"):
        return

    if not question.strip():
        st.warning("Enter a question first.")
        return

    try:
        with st.status("Working…", expanded=False) as status:
            status.update(label=f"Retrieving from {retriever.location}…")
            result = answer_question(
                question,
                retriever=retriever,
                client=client,
                settings=settings,
                total_chunks=budget,
            )
            status.update(label="Done", state="complete")
    except (RetrievalError, FileNotFoundError) as exc:
        st.error(f"**Retrieval failed.** {exc}")
        st.info("Build the index first: `python scripts/build_index.py`")
        return
    except Exception as exc:  # surfaced rather than swallowed, for a live demo
        st.error(f"**Request failed.** {type(exc).__name__}: {exc}")
        return

    st.success(
        f"Answered from {result.prompt.n_chunks_included} filing excerpts in "
        f"{result.timings['total']:.1f}s using **{result.llm.api_calls} LLM API call**."
    )
    _render_answer(result)


if __name__ == "__main__":
    main()
