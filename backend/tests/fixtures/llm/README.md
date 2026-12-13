Recorded LLM responses used by the mock provider. One JSON file per prompt ID and input hash:
`<prompt_id>/<first 24 hex of the request key>.json`, holding the prompt version, provider, model,
token counts, recording time and the response.

Only Public data is ever sent, so only Public responses are recorded here. Never record a request
that carries bank, policy or exposure data.

To record or refresh (needs GROQ_API_KEY in the root .env; run from the repo root):

    python scripts/eval_gold.py --raw data/raw/tonbo --simulated data/simulated \
        --outputs <dir> --llm groq --record-llm

Tests replay these files with `LLM_PROVIDER=mock`; a request with no fixture fails with FixtureMissing.
