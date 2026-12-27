Lost Demand report (ERP + Big Data), LaTeX source.

Build: latexmk -pdf main.tex   (pdfLaTeX; on Overleaf: upload the folder, main file main.tex).

images/stills/ holds the screenshots (film stills and captures). It is kept out of git on purpose:
copy it from ../film/report-stills/ plus the four captures before building elsewhere.
images/logos/ holds the tool logos (Simple Icons, CC0). Use \logo{name} in text or tables.
images/figures/ holds the two result figures as vector PDF, printed from results/summary/figures/*.svg (never redrawn by hand).
Design: ClassicThesis by Andre Miede (CTAN package classicthesis, KOMA-Script class). MiKTeX fetches the missing packages itself.
Diagrams are drawn in TikZ (styles in frontmatter/tikz-styles.tex).
