# Report

Outline, milestone notes (`notes/`), meeting summaries (`meetings/`), figures list and drafts (`drafts/`).

## Files outside Git

Large files are attached to the [release v1.0](https://github.com/akramnemri/odoo-search-lost-demand/releases/tag/v1.0):

| File | Content |
|---|---|
| `Lost_Demand_Report.pdf` | the final report |
| `ERP_Presentation.pptx`, `Big_Data_Presentation.pptx`, `ERP_Film.mp4`, `Big_Data_Film.mp4` | slides and films (made before the final results) |
| `report-screenshots.zip` | the screenshots of the report, needed to build it |
| `raw-results.zip` | the raw output of every recorded run; the tables made from it are in `results/summary/` |

To build the report: unpack `report-screenshots.zip` in the repository folder, then run `latexmk -pdf main.tex` in `docs/report/latex/`
(a LaTeX distribution such as MiKTeX or TeX Live is needed). To look at a recorded run, unpack `raw-results.zip` in the repository folder.
