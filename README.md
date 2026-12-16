# Pipeline Incident Analysis Agents

A set of small, transparent AI-ready agents that analyse public pipeline incident data and accident investigation reports. They score incident risk, find recurring failure patterns, cross-check regulator records against investigation findings, and flag items for review under U.S. gas pipeline reporting rules (49 CFR Part 191).

The project was built from the point of view of a pipeline integrity / operations manager: the agents do the reading and counting, and they **flag** issues. A qualified engineer makes the call.

## Key findings (public data)

| Source | Finding |
|---|---|
| CER (Canada), 2008–2026, 2,043 incidents | Corrosion and cracking was involved in **9 of 14** gas pipeline ruptures. |
| PHMSA gas transmission, 2010–2026, 273 ruptures | **102** ruptures were caused by corrosion and **82** by pipe or weld material failure. Together that is about two thirds. |
| PHMSA gas transmission, ruptures | **44.8%** of corrosion ruptures (39/87) happened on lines that cannot take in-line inspection (ILI) tools, against **26.1%** (40/153) for other causes. |
| PHMSA gas distribution, plastic pipe | Pipe, weld or joint failure was the cause in **30.5%** of incidents on plastic pipe installed before 1983 (29/95), against **7.8%** on pipe installed in 1983 or later (30/385). This matches NTSB's warning about early polyethylene pipe such as Aldyl A. |
| NTSB PIR-26/02 vs PHMSA record | The South Jordan, UT (2024) incident still lists the cause as "unknown" in its PHMSA record. NTSB later identified a crack in 1976 Aldyl A pipe caused by rock impingement. Flagged for review of supplemental reporting (§191.9(b)). |
| PHMSA gas distribution, 2018+ | In **112 of 215** records, more than 60 minutes passed between confirmed discovery and the NRC notification. This is a screening flag, not evidence of a violation. |

Shares are shares of incidents, not rates per mile of pipe.

## Agents

| File | What it does |
|---|---|
| `boru_hatti_ajani.py` | Reads CER incident data. Cleans it, scores each incident from 0 to 100 with explicit rules, and analyses yearly trends, root-cause categories and the time between the last inspection and the incident. Writes a Markdown report, a JSON summary and risk-scored CSVs. With `--llm` and an API key, it adds an executive summary written by Claude. |
| `phmsa_ajani.py` | Reads PHMSA gas distribution and transmission incident data. Breaks down causes, compares old and new plastic pipe, checks rupture causes against ILI capability, screens notification times and cross-checks NTSB reports against PHMSA records. |
| `metin_ajani.py` | Reads NTSB investigation reports (PDF). With an Anthropic API key it extracts structured fields (cause, damage mechanism, prior inspection findings, lessons) to a fixed schema. Without a key it reads the ready-made extractions in `rapor_cikarimlari.json`. In both cases it runs a rule-based 49 CFR 191 check: whether the regulation applies, whether the event meets the incident definition, notification and reporting duties, and items to review. |

The risk score and the regulatory check are rule-based and readable in the code, so every flag can be traced back to a rule.

## Data sources

The raw data is not included. Download it from:

- **CER**: [Pipeline Incident Data](https://open.canada.ca/data/dataset/7dffedc4-23fa-440c-a36d-adf5a6cc09f1), published under the Open Government Licence – Canada. Save it as `cer.csv`.
- **PHMSA**: [Distribution, Transmission & Gathering, LNG, and Liquid Accident and Incident Data](https://www.phmsa.dot.gov/data-and-statistics/pipeline/distribution-transmission-gathering-lng-and-liquid-accident-and-incident-data). Use "Gas Distribution Incident Data – January 2010 to present" (save as `dagitim.txt`) and "Gas Transmission & Gathering Incident Data – January 2010 to present" (save as `iletim.txt`).
- **NTSB**: [Pipeline accident reports](https://www.ntsb.gov/investigations/AccidentReports/Pages/pipeline.aspx). The extractions in this repo come from PAR-12/01 (Marshall, MI), PIR-22/01 (Hillsboro, KY) and PIR-26/02 (South Jordan, UT).
- **Regulation**: 49 CFR Part 191, as of 30 November 2026.

## Setup

```
pip install -r requirements.txt
```

Python 3.10 or later.

## Usage

```
python boru_hatti_ajani.py cer.csv --cikti cikti
python phmsa_ajani.py dagitim.txt --iletim iletim.txt --cikti cikti
python metin_ajani.py --json rapor_cikarimlari.json --cikti cikti
```

Results are written to the `cikti/` folder.

Optional, with an Anthropic API key set in the `ANTHROPIC_API_KEY` environment variable:

```
python metin_ajani.py new_report.pdf --cikti cikti
python boru_hatti_ajani.py cer.csv --cikti cikti --llm
```

Never commit an API key. Keep it in an environment variable.

## Limitations

- The risk score supports decisions; it is not an engineering assessment.
- The 49 CFR 191 check is informational and is not legal advice. Hazardous liquid lines fall under 49 CFR 195, which the agent flags as out of scope.
- Comparisons use shares of incidents. Rates per mile need PHMSA annual report data (planned).
- Notification-time screening depends on how operators recorded "confirmed discovery" and on data quality.
- For confidential company reports, use the agents locally without the API, or with a model running locally, and follow your organisation's data policies.

## Roadmap

- Incidents per 1,000 km using PHMSA annual report mileage
- Optional local model (e.g. Ollama) for PDF extraction without sending data off the machine
- Scheduled runs when new quarterly or monthly data is published

## License

MIT. See `LICENSE`.
