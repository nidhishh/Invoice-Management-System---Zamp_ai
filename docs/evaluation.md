# AP evaluation

From the repository root with the project virtual environment active, run

```powershell
python -m unittest tests.test_eval_ap -v
python scripts/eval_ap.py
```

Open `.cache/ap-eval/offline-dev/index.html`. Its sibling `results.json` includes evidence misses, tool order, recommendations and safety failures. The runner exits with code 1 if any case fails. No provider call is needed by default. Use `--live` only with an explicitly exported Gemini key and approval for billed calls. Token counts reflect reported usage only. No currency cost is inferred.

The default split contains 38 development scenarios. Freeze the candidate before running `--split reserved` on the 12 reserved synthetic cases. All 50 use the same fixture family and none establish accuracy on unseen supplier layouts. For real held-out PDFs use the separate eval_gemini.py workflow.

Each case starts in a fresh SQLite workspace. Revision cases first create an original held claim. The runner captures the rules disposition before investigation and records the final state and tool trace. These are observations from a single pipeline, not independent experimental arms. Field accuracy includes expected blank references. Grounding requires correct nonblank values and verified boxes. A scan is expected to hold under the single-reader policy. For live runs review scan dispositions against the independent reading before interpreting false holds.

Reviewer actions stop at initial disposition. No human handling times or model judge scores are measured. Review draft quality manually. Failed setup cases are flagged with error_type and zero timing. Repeated and conflicting headers are on the same page. The injection fixtures contain synthetic commands, and offline results cannot establish model resistance.

