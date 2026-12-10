# SIH VASP Attribution

Local prototype for **Automated Attribution of Unknown Cryptocurrency Wallets to Nearest Virtual Asset Service Providers (VASPs) through Blockchain Intelligence APIs**.

The application accepts an Ethereum wallet address, builds a bounded transaction graph from Blockchair data, and ranks only publicly sourced Binance, Coinbase, Kraken, and Bitstamp cluster labels. Every result is an explainable **probable association**, never proof of ownership. Bundled fixtures allow deterministic offline evaluation without changing the matching logic.

## Stack

- Backend: Python, FastAPI, Uvicorn, Requests
- Graph analysis: NetworkX and PyVis
- Frontend: HTML, CSS, JavaScript

## Run locally

1. Open this folder in VS Code.
2. Open the integrated terminal and create a virtual environment:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env` only if you want a local configuration file (no secret is required).
4. Start the app:

   ```powershell
   uvicorn app.main:app --reload
   ```

5. Visit http://127.0.0.1:8000 in your browser. Interactive API docs are at http://127.0.0.1:8000/docs.

## Matching policy

- The runtime cluster is `data/vasp_clusters.csv`. Each runtime row must be Ethereum-only, have a traceable public URL, and be marked `corroborated` or `official_disclosure`.
- Held-out addresses live in `data/test_wallets.csv`; they are never runtime labels. Run `python test_matcher.py` to check separation and report precision, recall, top-3 accuracy, and false-positive rate.
- Recent transactions come from Blockchair’s address dashboard with `transactions_instead_of_calls=true` and a deliberately bounded non-zero limit. The prototype inspects up to 25 target transactions, six first-hop counterparties, and eight second-hop nodes.
- Scores are evidence weights: direct cluster contact 60, one intermediary 30, two intermediaries 15, and 10 per independent corroborating path. Old and dust transfers are discounted. Attribution requires at least 70 and a 15-point lead.

## Important

An attribution score is an investigation lead, not proof of ownership or a legal conclusion. Before operational deployment, add analyst review, access control, audit trails, retention controls, and a validated provider integration.
