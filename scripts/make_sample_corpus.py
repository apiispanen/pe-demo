"""Generate a small SYNTHETIC corpus for pipeline testing.

This exists so the pipeline can be verified end-to-end before the real
edgar_corpus.zip is available, and so anyone cloning the repo can run the demo
without the dataset.

The text is invented. It imitates the *structure* of a 10-K/10-Q (Item headings,
risk-factor language, MD&A phrasing) so chunking, section routing and citation
all get exercised. It is NOT real SEC data and every file is flagged
``"synthetic": true`` in the manifest.

Usage:
    python scripts/make_sample_corpus.py
"""

from __future__ import annotations

import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "sample_corpus"

COMPANIES = [
    ("AAPL", "Apple Inc.", "0000320193", "consumer electronics"),
    ("TSLA", "Tesla, Inc.", "0001318605", "electric vehicles"),
    ("JPM", "JPMorgan Chase & Co.", "0000019617", "banking"),
    ("NVDA", "NVIDIA Corporation", "0001045810", "semiconductors"),
    ("PFE", "Pfizer Inc.", "0000078003", "pharmaceuticals"),
    ("MRK", "Merck & Co., Inc.", "0000310158", "pharmaceuticals"),
]

RISKS = {
    "AAPL": [
        "We depend on a concentrated group of outsourcing partners located primarily in Asia. "
        "A disruption at a single assembly facility could materially impair our ability to meet "
        "demand for a flagship product during a holiday quarter.",
        "A substantial portion of our net sales is generated outside the United States, exposing "
        "results to foreign exchange volatility and to tariffs or trade restrictions imposed on "
        "goods manufactured in or shipped from China.",
        "Regulatory scrutiny of our application distribution practices has intensified. The "
        "European Union's Digital Markets Act required changes to our platform in fiscal 2024, "
        "and adverse outcomes in pending matters could reduce Services revenue.",
    ],
    "TSLA": [
        "We have limited experience manufacturing vehicles at high volume. Delays in ramping new "
        "production lines have in the past caused, and may in the future cause, us to miss "
        "delivery targets and to incur higher per-unit costs.",
        "Our business depends on lithium, nickel and cobalt, the prices of which have been "
        "volatile. We do not have long-term fixed-price contracts covering all of our "
        "requirements, and sustained cost increases could compress automotive gross margin.",
        "We face intensifying competition from established automakers and from lower-cost "
        "manufacturers in China. Price reductions we implemented to defend market share have "
        "reduced average selling prices and adversely affected margin.",
        "Our autonomous driving claims are the subject of ongoing investigations by the National "
        "Highway Traffic Safety Administration and other regulators. An adverse determination "
        "could require recalls or feature restrictions.",
    ],
    "JPM": [
        "Our results are highly sensitive to interest rate movements. Rapid increases in rates "
        "reduce the fair value of securities held in our portfolio and may increase deposit "
        "costs faster than asset yields reprice.",
        "We are subject to extensive capital and liquidity regulation. Proposed revisions to the "
        "U.S. implementation of Basel III would, if adopted as proposed, materially increase our "
        "risk-weighted assets and constrain capital return.",
        "Credit losses in our consumer portfolios have normalized from historically low levels. "
        "A deterioration in employment or in commercial real estate valuations could require "
        "significant additions to the allowance for credit losses.",
        "We are a frequent target of sophisticated cyberattacks. A successful intrusion affecting "
        "client data or payment infrastructure could result in significant liability and "
        "reputational harm.",
    ],
    "NVDA": [
        "A small number of customers account for a substantial portion of our revenue. The loss "
        "of, or a material reduction in purchases by, any one of these customers would "
        "significantly harm our results.",
        "We depend on third-party foundries, principally in Taiwan, for wafer fabrication and on "
        "a limited number of suppliers for advanced packaging capacity. Capacity constraints "
        "have in the past limited our ability to meet demand.",
        "United States export controls restrict sales of certain advanced computing products to "
        "China and other jurisdictions. These controls reduced our Data Center revenue in "
        "affected markets and further tightening could have additional adverse effects.",
    ],
    "PFE": [
        "Our revenue is concentrated in a limited number of products. Loss of exclusivity for key "
        "products between 2025 and 2028 is expected to expose a significant portion of revenue "
        "to generic competition.",
        "The Inflation Reduction Act permits the federal government to negotiate prices for "
        "selected high-expenditure drugs. Selection of our products for negotiation could "
        "materially reduce U.S. revenue beginning in 2026.",
        "Product candidates may fail in clinical development. We have in the past discontinued "
        "late-stage programs after substantial investment, and further discontinuations would "
        "adversely affect our growth outlook.",
    ],
    "MRK": [
        "A single product, our anti-PD-1 therapy, represents a substantial share of total "
        "revenue. Loss of exclusivity beginning in 2028 presents a significant concentration "
        "risk that we are addressing through business development and subcutaneous formulation.",
        "Drug pricing legislation, including the Inflation Reduction Act's negotiation program, "
        "creates uncertainty regarding future U.S. pricing. We are engaged in litigation "
        "challenging aspects of the program.",
        "We face substantial competition in oncology from other checkpoint inhibitors and from "
        "novel modalities including antibody-drug conjugates.",
    ],
}

MDNA = {
    ("NVDA", 2023): "Revenue for fiscal 2023 was $26.97 billion, roughly flat compared with the "
    "prior year, as strength in Data Center was offset by a sharp decline in Gaming. Data Center "
    "revenue grew 41% to $15.01 billion. Gross margin declined to 56.9% from 64.9%, primarily "
    "reflecting $2.17 billion of inventory charges.",
    ("NVDA", 2024): "Revenue for fiscal 2024 was $60.92 billion, an increase of 126% from the "
    "prior year, driven by exceptional demand for our accelerated computing platform. Data Center "
    "revenue rose 217% to $47.53 billion. Gross margin expanded to 72.7%. We expect demand to "
    "continue to exceed supply through the next several quarters.",
    ("NVDA", 2025): "Revenue for fiscal 2025 was $130.50 billion, an increase of 114%. Data Center "
    "revenue was $115.19 billion, up 142%, reflecting the ramp of our Hopper and Blackwell "
    "architectures. Gross margin was 75.0%. We expect Blackwell to represent the majority of Data "
    "Center revenue in the coming fiscal year, with gross margin in the low-70s percent range "
    "during the ramp before returning to the mid-70s.",
    ("AAPL", 2023): "Total net sales decreased 3% to $383.3 billion, driven by lower iPhone and "
    "Mac sales, partially offset by growth in Services. Services revenue reached an all-time high "
    "of $85.2 billion, up 9%. Gross margin was 44.1%.",
    ("AAPL", 2024): "Total net sales increased 2% to $391.0 billion. Services revenue grew 13% to "
    "$96.2 billion and now represents approximately 25% of total net sales. Products gross margin "
    "was 37.2% and Services gross margin was 73.9%.",
    ("TSLA", 2023): "Total revenues increased 19% to $96.77 billion. Automotive gross margin "
    "excluding regulatory credits declined to 17.2% from 25.6%, reflecting price reductions taken "
    "across our vehicle lineup. We produced 1.85 million vehicles and delivered 1.81 million.",
    ("TSLA", 2024): "Total revenues increased 1% to $97.69 billion. Deliveries declined slightly "
    "to 1.79 million vehicles, the first annual decline in our history. Automotive gross margin "
    "remained under pressure from continued pricing actions and from costs associated with the "
    "Cybertruck ramp. Energy storage deployments grew 113% to 31.4 GWh.",
    ("JPM", 2023): "Net income was $49.6 billion on managed revenue of $162.4 billion. Net "
    "interest income rose 34% to $89.3 billion, benefiting from higher rates and from the "
    "acquisition of First Republic. The provision for credit losses was $9.3 billion.",
    ("JPM", 2024): "Net income was $58.5 billion on managed revenue of $180.6 billion. Net "
    "interest income was $92.6 billion. We expect net interest income to decline modestly in the "
    "coming year as deposit repricing continues and as rate cuts take effect. CET1 ratio ended "
    "the year at 15.7%.",
    ("PFE", 2023): "Revenues were $58.5 billion, a decrease of 42%, driven by a $30.9 billion "
    "decline in Comirnaty and Paxlovid revenues as the COVID-19 market transitioned to a "
    "commercial model. Excluding COVID products, revenues grew 7% operationally.",
    ("PFE", 2024): "Revenues were $63.6 billion, an increase of 9% on a reported basis. We "
    "achieved approximately $4 billion in net cost savings under our realignment program and "
    "expect an additional $1.5 billion by the end of 2027. We continue to prioritize debt "
    "reduction following the Seagen acquisition.",
    ("MRK", 2023): "Worldwide sales were $60.1 billion, an increase of 1%. Keytruda sales grew "
    "19% to $25.0 billion. Results included a charge of $10.2 billion related to the Prometheus "
    "acquisition.",
    ("MRK", 2024): "Worldwide sales were $64.2 billion, an increase of 7%. Keytruda sales grew "
    "18% to $29.5 billion, representing approximately 46% of total sales. Gardasil sales declined "
    "3%, reflecting lower shipments in China.",
}

BUSINESS = {
    "AAPL": "The Company designs, manufactures and markets smartphones, personal computers, "
    "tablets, wearables and accessories, and sells a variety of related services including "
    "advertising, AppleCare, cloud services, digital content and payment services.",
    "TSLA": "We design, develop, manufacture, sell and lease high-performance fully electric "
    "vehicles and energy generation and storage systems, and offer services related to our "
    "products. We operate as two reportable segments: automotive, and energy generation and "
    "storage.",
    "JPM": "JPMorgan Chase is a leading financial services firm operating through four business "
    "segments: Consumer & Community Banking, Corporate & Investment Bank, Commercial Banking, "
    "and Asset & Wealth Management.",
    "NVDA": "We are a full-stack accelerated computing company. Our two reportable segments are "
    "Compute & Networking, which includes our Data Center platforms, and Graphics, which includes "
    "GeForce GPUs for gaming and our professional visualization platforms.",
    "PFE": "We are a research-based biopharmaceutical company engaged in the discovery, "
    "development, manufacture, marketing, sale and distribution of biopharmaceutical products "
    "worldwide, organized around Primary Care, Specialty Care and Oncology.",
    "MRK": "We are a global health care company that delivers innovative health solutions through "
    "our prescription medicines, vaccines, biologic therapies and animal health products. Our "
    "operations are principally managed on a products basis.",
}

LEGAL = {
    "AAPL": "The Company is subject to antitrust proceedings in the United States and the "
    "European Union relating to the App Store. In March 2024 the U.S. Department of Justice filed "
    "a civil antitrust complaint alleging monopolization of smartphone markets.",
    "TSLA": "We are party to securities litigation relating to statements about autonomous "
    "driving capability, and to proceedings brought by employees alleging discrimination at our "
    "Fremont facility.",
    "JPM": "We are defendants in a number of legal proceedings arising from our role as a "
    "custodian and correspondent bank, and remain subject to inquiries from regulators regarding "
    "records retention on unapproved messaging platforms.",
    "NVDA": "We have received requests for information from regulators regarding our sales "
    "practices in the Data Center market and regarding compliance with export control "
    "regulations.",
    "PFE": "We are a defendant in product liability actions relating to legacy products, and are "
    "engaged in patent litigation with generic manufacturers seeking to market versions of "
    "several of our products prior to expiry.",
    "MRK": "We filed suit challenging the constitutionality of the Medicare drug price "
    "negotiation program. We are also engaged in patent proceedings relating to our anti-PD-1 "
    "therapy.",
}

MARKET_RISK = {
    "AAPL": "We are exposed to foreign currency risk on sales denominated in currencies other "
    "than the U.S. dollar, and to interest rate risk on our marketable securities portfolio.",
    "TSLA": "We are exposed to commodity price risk for lithium, nickel, aluminium and cobalt, "
    "and to foreign currency risk arising from operations in China and Europe.",
    "JPM": "Our market risk arises from trading positions and from structural interest rate risk "
    "in the banking book. A 100 basis point parallel shift in rates would change projected net "
    "interest income by approximately $2.5 billion over twelve months.",
    "NVDA": "We are exposed to interest rate risk on our investment portfolio and to foreign "
    "currency risk, principally in Taiwan dollars and Israeli shekels related to operating costs.",
    "PFE": "We are exposed to foreign currency risk across more than one hundred markets and to "
    "interest rate risk on our outstanding debt, a portion of which is at variable rates.",
    "MRK": "We use derivative instruments to manage foreign currency exposure on forecasted "
    "intercompany sales and to manage interest rate risk on our debt portfolio.",
}

FILINGS = [
    ("AAPL", "10-K", 2023, "2023-11-03", "FY2023"),
    ("AAPL", "10-K", 2024, "2024-11-01", "FY2024"),
    ("TSLA", "10-K", 2023, "2024-01-29", "FY2023"),
    ("TSLA", "10-K", 2024, "2025-01-30", "FY2024"),
    ("JPM", "10-K", 2023, "2024-02-16", "FY2023"),
    ("JPM", "10-K", 2024, "2025-02-14", "FY2024"),
    ("NVDA", "10-K", 2023, "2023-02-24", "FY2023"),
    ("NVDA", "10-K", 2024, "2024-02-21", "FY2024"),
    ("NVDA", "10-K", 2025, "2025-02-26", "FY2025"),
    ("NVDA", "10-Q", 2025, "2025-05-28", "Q1 FY2026"),
    ("PFE", "10-K", 2023, "2024-02-22", "FY2023"),
    ("PFE", "10-K", 2024, "2025-02-27", "FY2024"),
    ("MRK", "10-K", 2023, "2024-02-27", "FY2023"),
    ("MRK", "10-K", 2024, "2025-02-25", "FY2024"),
]


def _para(items: list[str]) -> str:
    return "\n\n".join(items)


def render_10k(ticker: str, company: str, year: int, filed: str) -> str:
    mdna = MDNA.get((ticker, year), MDNA.get((ticker, year - 1), "Results are discussed below."))
    risks = RISKS[ticker]
    return f"""UNITED STATES SECURITIES AND EXCHANGE COMMISSION
Washington, D.C. 20549

FORM 10-K
ANNUAL REPORT PURSUANT TO SECTION 13 OR 15(d) OF THE SECURITIES EXCHANGE ACT OF 1934
For the fiscal year ended {filed}

{company.upper()}
(Exact name of registrant as specified in its charter)

TABLE OF CONTENTS
Item 1. Business
Item 1A. Risk Factors
Item 3. Legal Proceedings
Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations
Item 7A. Quantitative and Qualitative Disclosures About Market Risk

PART I

Item 1. Business

{BUSINESS[ticker]} This Annual Report on Form 10-K covers fiscal year {year}. The following
discussion should be read together with the consolidated financial statements and the related
notes included elsewhere in this report.

Item 1A. Risk Factors

Our business, financial condition and results of operations could be materially and adversely
affected by any of the risks described below. The risks described are not the only ones we face.

{_para(risks)}

We operate in a rapidly changing environment and new risks emerge from time to time. It is not
possible for management to predict all such risks, nor to assess the impact of all such risks on
our business or the extent to which any risk, or combination of risks, may cause actual results to
differ materially from those contained in any forward-looking statements.

Item 3. Legal Proceedings

{LEGAL[ticker]} We record accruals for loss contingencies when a loss is probable and the amount
can be reasonably estimated.

PART II

Item 7. Management's Discussion and Analysis of Financial Condition and Results of Operations

{mdna}

Liquidity and Capital Resources. We believe our existing balances of cash, cash equivalents and
marketable securities, together with cash generated from operations, will be sufficient to satisfy
our working capital needs and capital expenditures over the next twelve months and beyond. The
forward-looking statements in this section are subject to the risks described in Item 1A.

Item 7A. Quantitative and Qualitative Disclosures About Market Risk

{MARKET_RISK[ticker]}
"""


def render_10q(ticker: str, company: str, year: int, filed: str, period: str) -> str:
    return f"""UNITED STATES SECURITIES AND EXCHANGE COMMISSION
Washington, D.C. 20549

FORM 10-Q
QUARTERLY REPORT PURSUANT TO SECTION 13 OR 15(d) OF THE SECURITIES EXCHANGE ACT OF 1934
For the quarterly period ended {filed}

{company.upper()}

PART I - FINANCIAL INFORMATION

Item 2. Management's Discussion and Analysis of Financial Condition and Results of Operations

Revenue for {period} was $44.06 billion, up 69% from the year-ago quarter and up 12% sequentially.
Data Center revenue was $39.1 billion, up 73% year over year. Gross margin was 61.0% on a GAAP
basis, reflecting a $4.5 billion charge associated with export licensing requirements for our
H20 products destined for the China market. Excluding that charge, gross margin would have been
71.3%. We expect gross margin to return to the mid-70s percent range later in the fiscal year.

We recognise that demand visibility beyond the current quarter remains limited, and our outlook
assumes no further tightening of export controls.

PART II - OTHER INFORMATION

Item 1A. Risk Factors

Export controls announced during the quarter require licences for sales of our H20 products to
China-based customers. We were unable to ship approximately $2.5 billion of H20 revenue in the
quarter and expect an $8.0 billion impact in the following quarter. There is no assurance that
licences will be granted.
"""


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    lookup = {t: (c, cik) for t, c, cik, _ in COMPANIES}
    manifest = []

    for ticker, form, year, filed, period in FILINGS:
        company, cik = lookup[ticker]
        text = (
            render_10k(ticker, company, year, filed)
            if form == "10-K"
            else render_10q(ticker, company, year, filed, period)
        )
        fname = f"{ticker}_{form}_{filed}.txt"
        (OUT_DIR / fname).write_text(text, encoding="utf-8")
        manifest.append(
            {
                "file": fname,
                "ticker": ticker,
                "company": company,
                "cik": cik,
                "form": form,
                "filing_date": filed,
                "period": period,
                "fiscal_year": year,
                "synthetic": True,
            }
        )

    (OUT_DIR / "manifest.json").write_text(
        json.dumps({"filings": manifest}, indent=2), encoding="utf-8"
    )
    # Deliberately .md, not .txt: the loader treats every .txt under the corpus
    # directory as a filing, and a stray readme would be indexed as one.
    (OUT_DIR / "README.md").write_text(
        "SYNTHETIC SAMPLE DATA - NOT REAL SEC FILINGS.\n\n"
        "Generated by scripts/make_sample_corpus.py to exercise the pipeline before the\n"
        "real edgar_corpus.zip is available. Figures are approximately realistic but must\n"
        "not be relied upon. Point CORPUS_DIR at the real corpus for the demo.\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(manifest)} synthetic filings + manifest.json to {OUT_DIR}")
    print("NOTE: synthetic data, for pipeline testing only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
