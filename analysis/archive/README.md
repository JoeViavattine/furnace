# Archive

Retired scripts, kept for reference. Not used by any service or current workflow.

| File | What it was | Why retired |
|---|---|---|
| `dashboard.py` | Streamlit phone dashboard for the desk fan | Replaced by `../dashboard_lite.py`; Streamlit's live connection breaks behind the phone's Norton VPN |
| `plot_summary.py` | Plots the peak-summary log from the early on-Feather FFT firmware | That firmware was replaced by raw streaming |
| `notifier.py` | ntfy phone alerts when the desk fan's setting changed (reads `data/live.jsonl` from `logger.py`) | Desk-fan only. Starting point for future alerts (e.g. high CO2, PM spikes) |

To run one again, move it back to `analysis/`: they expect `../data` and the
shared modules (`rawformat.py`, `features.py`) next to them.
