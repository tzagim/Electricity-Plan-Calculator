#!/usr/bin/env python3
"""Pull the current household tariffs from the IEC public API into plans.json.

Uses the same unauthenticated endpoints as py-iec-api / the IEC Home Assistant
integration (https://github.com/GuyKh/py-iec-api, iec_api/static_data.py):

  * calculators/gadget  -> homeRate (kWh price, ex-VAT) and vat (%)
  * tariffs/contentpages/homeelectricitytariff -> monthly distribution (חלוקה)
    and supply (אספקה) charges for single- and three-phase meters, and the
    yearly capacity charge (קיבולת) per KVA

Only the numeric values in plans.json are replaced (by regex), so the file's
hand-made formatting is preserved. If anything looks wrong the script exits
with an error and leaves plans.json untouched.

Standard library only - no pip install needed.
"""

import base64
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = "https://iecapi.iec.co.il/api/"
GADGET_URL = API + "content/he-IL/calculators/gadget"
TARIFF_URL = API + "content/he-IL/content/tariffs/contentpages/homeelectricitytariff"

HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "he,en;q=0.9",
    "origin": "https://www.iec.co.il",
    "referer": "https://www.iec.co.il/",
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36"
    ),
}

PLANS = Path(__file__).resolve().parent.parent / "plans.json"


def get_json(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def cell_number(cell):
    """Table cells hold base64-encoded numbers; return float or None."""
    value = cell.get("value") if isinstance(cell, dict) else None
    if not value:
        return None
    try:
        return float(base64.b64decode(value).decode("utf-8").replace(",", ""))
    except Exception:
        pass
    try:
        return float(str(value).replace(",", ""))
    except Exception:
        return None


def row_ex_vat(row, vat_mult):
    """Return the ex-VAT value of a tariff row.

    py-iec-api reads column 2 and documents it as VAT-inclusive. If the row
    also has an ex-VAT column we use it directly; otherwise divide by VAT.
    """
    nums = [n for n in (cell_number(c) for c in row) if n is not None and n > 0]
    if not nums:
        raise ValueError(f"no numeric value in row: {row}")
    if len(nums) >= 2:
        lo, hi = min(nums), max(nums)
        if abs(hi / lo - vat_mult) < 0.01:
            return lo
    incl = cell_number(row[2])
    if incl is None:
        raise ValueError(f"column 2 is not numeric: {row}")
    return incl / vat_mult


def fetch():
    gadget = get_json(GADGET_URL)["gadget_Calculator_Rates"]
    vat_pct = float(gadget["vat"])
    vat_mult = round(1 + vat_pct / 100, 4)
    kwh_ex = float(gadget["homeRate"])

    comps = get_json(TARIFF_URL)["components"]
    dist_1p = row_ex_vat(comps[2]["table"][1], vat_mult)
    dist_3p = row_ex_vat(comps[2]["table"][2], vat_mult)
    supply_1p = row_ex_vat(comps[3]["table"][1], vat_mult)
    supply_3p = row_ex_vat(comps[3]["table"][2], vat_mult)
    capacity = row_ex_vat(comps[5]["table"][1], vat_mult)  # ₪ per KVA per year

    values = {
        "vat": vat_mult,
        "baseRate": round(kwh_ex, 4),
        "distribution1p": round(dist_1p, 2),
        "supply1p": round(supply_1p, 2),
        "distribution3p": round(dist_3p, 2),
        "supply3p": round(supply_3p, 2),
        "capacityPerKva": round(capacity, 2),
    }

    # Sanity bounds so a changed page layout can't write garbage.
    if not 1.0 < values["vat"] < 1.3:
        raise ValueError(f"suspicious VAT: {values['vat']}")
    if not 0.3 < values["baseRate"] < 1.2:
        raise ValueError(f"suspicious kWh rate: {values['baseRate']}")
    for key in ("distribution1p", "supply1p", "distribution3p", "supply3p"):
        if not 3 < values[key] < 60:
            raise ValueError(f"suspicious {key}: {values[key]}")
    if not 2 < values["capacityPerKva"] < 20:
        raise ValueError(f"suspicious capacity rate: {values['capacityPerKva']}")
    return values


def replace_number(text, key, value):
    pattern = rf'("{key}"\s*:\s*)[0-9.]+'
    new_text, count = re.subn(pattern, rf"\g<1>{value}", text, count=1)
    if count != 1:
        raise ValueError(f'key "{key}" not found in plans.json')
    return new_text


def main():
    try:
        values = fetch()
    except Exception as ex:  # noqa: BLE001
        print(f"Failed to fetch IEC tariffs: {ex}", file=sys.stderr)
        return 1

    with open(PLANS, encoding="utf-8", newline="") as fh:  # keep CRLF line endings
        original = fh.read()
    text = original
    for key, value in values.items():
        text = replace_number(text, key, value)

    if text == original:
        print("Tariffs unchanged:", values)
        return 0

    today = datetime.now(timezone.utc).strftime("%d/%m/%Y")
    text = re.sub(r'("tariffsUpdated"\s*:\s*")[^"]*(")', rf"\g<1>{today}\g<2>", text, count=1)
    json.loads(text)  # make sure we still have valid JSON
    with open(PLANS, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    print("Tariffs updated:", values)
    return 0


if __name__ == "__main__":
    sys.exit(main())
