"""Optional AI step: read container type and fill volume from packaging text when
the fixed rules return nothing. Off by default (config/rules.yaml -> ai.enabled).
The model may only fill the fixed fields below; results stay verified = FALSE."""
import json
import os

import requests

FIELDS = ["container_type", "fill_volume_ml", "units_per_pack"]
PROMPT = (
    "Extract packaging facts from this FDA package description. Use ONLY the text given. "
    "Return JSON with keys container_type (VIAL, AMPULE, SYRINGE, BAG, CARTRIDGE or empty), "
    "fill_volume_ml (number as text or empty) and units_per_pack (integer as text or empty). "
    "If a value is not stated, return an empty string. Text: "
)


def fill_gaps(label_facts, cfg):
    ai = cfg["rules"].get("ai", {})
    key = os.environ.get(ai.get("api_key_env", "ANTHROPIC_API_KEY"))
    if not ai.get("enabled") or not key or label_facts.empty:
        return label_facts
    gaps = label_facts["container_type"].eq("") | label_facts["fill_volume_ml"].eq("")
    for i in label_facts[gaps].index:
        try:
            r = requests.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": ai["model"], "max_tokens": 200,
                      "messages": [{"role": "user", "content": PROMPT + str(label_facts.at[i, "description"])}]},
                timeout=60,
            )
            body = r.json()
            if body.get("stop_reason") == "refusal":
                continue
            # the reply can start with a thinking block: take the first text block
            text = next(b["text"] for b in body.get("content", []) if b.get("type") == "text")
            data = json.loads(text[text.find("{"): text.rfind("}") + 1])
            for f in FIELDS:
                if not label_facts.at[i, f] and data.get(f):
                    label_facts.at[i, f] = str(data[f])
            label_facts.at[i, "rule"] = (label_facts.at[i, "rule"] + "+ai").strip("+")
        except Exception:
            continue  # leave the gap empty; a person fills it during verification
    return label_facts
