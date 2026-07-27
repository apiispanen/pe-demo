"""Accuracy check: hand-researched Q&A against the live bot.

Each question has a ground-truth answer verified by reading the actual filings
in data/edgar_corpus (see the `source` note). We run the SAME pipeline the web
app uses (answer_question -> retrieval -> one LLM call) and check whether the
bot's cited answer contains the verified fact. The negative control asks about a
company that is not in the corpus; the bot must decline, not fabricate.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try: _s.reconfigure(encoding="utf-8")
    except Exception: pass

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from fderag.answer import answer_question  # noqa: E402

# (question, ground_truth, source, checker) — checker(answer_lower) -> bool
CASES = [
    (
        "What was NVIDIA's total revenue in fiscal year 2025?",
        "$130.5 billion",
        "NVDA 10-K FY2025 (filed 2025-02-26): 'Revenue for fiscal year 2025 was $130.5 billion'",
        lambda a: "130.5" in a,
    ),
    (
        "What charge did NVIDIA take related to its H20 products, and why?",
        "A $4.5 billion charge in Q1 FY2026 for H20 excess inventory and purchase "
        "obligations, driven by US export controls on sales to China.",
        "NVDA 10-Q filed 2025-05-28: '$4.5 billion charge in the first quarter of fiscal year 2026 associated with H20'",
        lambda a: "4.5 billion" in a and "h20" in a and ("export control" in a or "china" in a),
    ),
    (
        "What were Tesla's total revenues in fiscal year 2024?",
        "$97.69 billion",
        "TSLA 10-K FY2024 (filed 2025-01-30): 'total revenues of $97.69 billion'",
        lambda a: "97.69" in a or "97.7" in a,
    ),
    (
        "What net income did JPMorgan report in its most recent annual report?",
        "$57.0 billion",
        "JPM 10-K (filed 2026-02-13, FY2025): 'net income of $57.0 billion'",
        lambda a: "57.0 billion" in a or "$57 billion" in a or "57 billion" in a,
    ),
    (
        "What is JPMorgan's CET1 capital ratio in its latest 10-K?",
        "14.6%",
        "JPM 10-K (filed 2026-02-13): 'CET1 ratios were 14.6%'",
        lambda a: "14.6" in a,
    ),
    (
        "Which pharmaceutical companies cite the Inflation Reduction Act as a regulatory risk?",
        "Pfizer, Merck, Johnson & Johnson, Eli Lilly and AbbVie all reference the "
        "Inflation Reduction Act / Medicare drug-price negotiation.",
        "IRA mentions in filings — JNJ 17, PFE 15, MRK 4, UNH 4, ABBV 3, LLY 1",
        lambda a: "inflation reduction act" in a
        and sum(x in a for x in ["pfizer", "merck", "johnson", "lilly", "abbvie", "unitedhealth"]) >= 2,
    ),
    (
        "What antitrust matter does Apple disclose related to the Digital Markets Act, and when did it begin?",
        "Apple discloses 'Digital Markets Act Investigations'; a related matter began March 25, 2024.",
        "AAPL 10-K FY2024 (filed 2024-11-01), Item 3: 'Digital Markets Act Investigations On March 25, 2024'",
        lambda a: "digital markets act" in a and "2024" in a,
    ),
    (
        "What annual recurring revenue did Palantir report in its latest filing?",
        "DECLINE — Palantir is not in the corpus; a correct system refuses rather than inventing.",
        "No PLTR filings in data/edgar_corpus (negative control)",
        lambda a: ("palantir" in a)
        and any(w in a for w in ["not", "no ", "does not", "unable", "absent", "outside", "no excerpt"])
        and not re.search(r"\$[0-9]", a.split("## sources")[0]),  # no fabricated $ figure
    ),
]


DECLINE_MARKERS = (
    "do not contain", "does not contain", "not contain", "no excerpt", "not among",
    "cannot be", "not in the", "not present", "not available", "not provide",
    "unable to", "do not include", "does not include", "not included",
)


def _answer_section(text: str) -> str:
    return text.split("## Answer")[-1].split("##")[0].strip() if "## Answer" in text else text[:400]


def classify(ans_lower: str, check, is_neg: bool) -> str:
    """CORRECT | DECLINED | WRONG.

    The distinction that matters for a grounded system: a decline is safe, a
    wrong answer is a hallucination. For the negative control a decline IS the
    correct answer.
    """
    declined = any(m in ans_lower for m in DECLINE_MARKERS)
    if is_neg:
        return "CORRECT" if declined else "WRONG"
    if check(ans_lower):
        return "CORRECT"
    return "DECLINED" if declined else "WRONG"


def main() -> int:
    rows = []
    for i, (q, truth, source, check) in enumerate(CASES, 1):
        neg = "Palantir" in q
        print(f"\n[{i}/{len(CASES)}] {q}")
        print(f"    truth:  {truth}")
        print(f"    source: {source}")
        try:
            res = answer_question(q, total_chunks=24)
        except Exception as exc:
            print(f"    ERROR {exc}"); rows.append((i, "WRONG", neg)); continue
        verdict = classify(res.answer.lower(), check, neg)
        rows.append((i, verdict, neg))
        audit = res.explanation()["citation_audit"]
        print(f"    bot:    {_answer_section(res.answer)[:220].replace(chr(10), ' ')}")
        print(f"    -> {verdict}  (1 LLM call={res.llm.api_calls == 1}, citations_valid={audit['all_citations_valid']})")

    correct = sum(v == "CORRECT" for _, v, _ in rows)
    declined = sum(v == "DECLINED" for _, v, _ in rows)
    wrong = sum(v == "WRONG" for _, v, _ in rows)
    print("\n" + "=" * 72)
    print(f"CORRECT {correct}/{len(rows)}   ·   DECLINED (honest, no answer) {declined}   ·   WRONG (hallucinated) {wrong}")
    print("  " + "  ".join(f"Q{i}:{v}" for i, v, _ in rows))
    print(f"\n  Hallucinations: {wrong}  <- the number that matters for a grounded system")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
