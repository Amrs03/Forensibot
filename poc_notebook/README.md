# ForensiBot POC notebook

A step-by-step notebook that runs the real ForensiBot agent inside a simulated environment
(synthetic images, scripted quality scores, no real fingerprint data).

- **Just want to read it?** Open `ForensiBot_POC.html` in a browser. Nothing to install.
- **Want to run it?** Three commands, from the `forensibot/` folder (needs [uv](https://docs.astral.sh/uv/)):

```bash
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e "ai-pipeline[dev]" -r poc/requirements.txt
.venv/bin/jupyter lab poc/ForensiBot_POC.ipynb
```

Then choose *Run → Run All Cells*. It takes about 15 seconds, works offline and costs nothing.

(Without uv: `python3.13 -m venv .venv`, then `.venv/bin/pip install -e "ai-pipeline[dev]" -r poc/requirements.txt`.
Python 3.11 to 3.13 work; newer versions may lack packages.)

## Live Claude (optional)

By default section 7 shows a recording of an earlier live run (`live_runs/*.json`). To call the
real model, put `ANTHROPIC_API_KEY=...` in `ai-pipeline/.env` and set `USE_LIVE_CLAUDE = True`
in section 7. A live run takes about 30 seconds and makes paid API calls.

## Files

| File | What it is |
|---|---|
| `ForensiBot_POC.ipynb` | The notebook, saved with its outputs. |
| `ForensiBot_POC.html` | The same content as a web page. |
| `poc_helpers.py` | Synthetic images, charts, tables and the small case builder used by the notebook. |
| `requirements.txt` | Extra packages the notebook needs (Jupyter, matplotlib, PyMuPDF...). |
| `live_runs/` | Recordings of live Claude runs (case, audit log, model turns; no secrets). |
| `out/` | PDF reports and synthetic evidence images written while the notebook runs. |

To re-run headless and refresh the HTML:

```bash
cd poc
../.venv/bin/jupyter nbconvert --to notebook --execute --inplace ForensiBot_POC.ipynb
../.venv/bin/jupyter nbconvert --to html ForensiBot_POC.ipynb
```
