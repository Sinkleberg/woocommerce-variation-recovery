"""Compare storefront pixels, then generate portable evidence from a passing fixture run."""
import argparse
import hashlib
import html
import json
from pathlib import Path
import shutil

from PIL import Image, ImageChops

STAGES = ("before", "after", "restored")


def pixels(left, right):
    with Image.open(left) as a, Image.open(right) as b:
        if a.size != b.size:
            raise ValueError("Captured storefront dimensions differ")
        histogram = ImageChops.difference(a.convert("RGB"), b.convert("RGB")).split()
        any_change = ImageChops.lighter(ImageChops.lighter(histogram[0], histogram[1]), histogram[2])
        return a.width * a.height - any_change.histogram()[0]


def verify_pixels(scratch):
    baseline = scratch / "before.png"
    changed = pixels(baseline, scratch / "after.png")
    reverted = pixels(baseline, scratch / "restored.png")
    if not changed or reverted:
        raise ValueError(f"Expected a changed storefront and exact pixel restoration, found {changed}/{reverted}")
    return {"changed_pixels_after_batch": changed, "different_pixels_after_restore": reverted}


def buyer_html(result):
    def stock(phase):
        return sum(row["stock"] for row in result[phase]["variation_rows"])

    labels = {
        "before": ("Baseline", "Original display"),
        "after": ("Applied", "Price, stock and tax update"),
        "restored": ("Restored", "Full database recovery"),
    }
    cards = ""
    for phase in STAGES:
        label, summary = labels[phase]
        screen = result["screens"][phase]
        price = html.escape(screen["price"])
        stock_text = html.escape(screen["stock"])
        tax = f'{result[phase]["tax_bp"] / 100:g}'
        cards += f"""
      <article>
        <div class="step">{label}</div>
        <h2>{summary}</h2>
        <div class="screen"><img src="{phase}.png" alt="Actual {phase} WooCommerce product view"></div>
        <div class="observed"><strong>{price}</strong><span>{stock_text} &middot; {tax}% fixture tax</span></div>
      </article>"""

    table_count = result["whole_database"]["tables_restored"]
    variant_count = len(result["after"]["variation_rows"])
    before_units, after_units, restored_units = (stock(phase) for phase in STAGES)
    changed_pixels = result["pixels"]["changed_pixels_after_batch"]
    restored_pixels = result["pixels"]["different_pixels_after_restore"]
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WooCommerce variation recovery</title>
<style>
:root{{font:16px system-ui,sans-serif;color:#213631;background:#edf1eb;font-synthesis:none}}
*{{box-sizing:border-box}}
body{{margin:0}}
main{{width:min(100%,1440px);margin:0 auto;padding:42px 52px 36px}}
header{{display:flex;justify-content:space-between;align-items:flex-start;gap:28px}}
h1{{font-weight:770;line-height:1.02;letter-spacing:-.05em;font-size:52px;margin:0 0 11px;color:#183832}}
.subtitle{{font-size:16px;color:#465f56;margin:0}}
.context{{border:1px solid #a0b7a9;border-radius:100px;padding:9px 16px;text-align:center;font-size:12px;color:#314f44;white-space:nowrap}}
.metrics{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin:29px 0 24px}}
.metric{{padding:12px 18px;background:#183c34;border-radius:10px;color:white}}
.metric b{{display:block;font-size:26px;letter-spacing:-.04em}}
.metric span{{font-size:12px;color:#d4e6de}}
.screens{{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}}
article{{min-width:0;background:#fff;border:1px solid #c9d6cd;border-radius:14px;padding:14px;box-shadow:0 8px 17px #264a3920}}
.step{{font-size:11px;font-weight:730;letter-spacing:.09em;text-transform:uppercase;color:#556c62}}
h2{{font-size:19px;line-height:1.12;letter-spacing:-.028em;margin:5px 0 13px}}
.screen{{overflow:hidden;border:1px solid #d5dfd6;border-radius:8px;background:#f5f6f0}}
img{{width:100%;display:block;height:auto}}
.observed{{display:flex;align-items:baseline;justify-content:space-between;gap:3px;margin:11px 1px 2px}}
.observed strong{{font-size:22px;color:#15513f}}
.observed span{{font-size:11px;color:#4b6659;white-space:nowrap}}
footer{{display:flex;justify-content:space-between;gap:24px;border-top:1px solid #bbcdc0;margin-top:23px;padding-top:13px;font-size:12px;color:#436154}}
footer strong{{color:#1b4b38}}
@media(max-width:860px){{main{{padding:28px 22px}} header,footer{{display:block}} .context{{display:inline-block;margin-top:16px}} h1{{font-size:37px}}}}
@media(max-width:675px){{.metrics,.screens{{grid-template-columns:1fr}} footer span{{display:block;margin-bottom:6px}}}}
</style>
</head>
<body>
<main>
  <header>
    <div><h1>WooCommerce variation recovery</h1>
      <p class="subtitle">Slate / Desk lamp &middot; bulk catalog update, controlled failure and storefront rollback</p></div>
    <div class="context">Disposable store &middot; fictional catalog</div>
  </header>
  <section class="metrics" aria-label="Verified results">
    <div class="metric"><b>{variant_count} / {variant_count}</b><span>Variation IDs preserved</span></div>
    <div class="metric"><b>{before_units} &rarr; {after_units} &rarr; {restored_units}</b><span>Stock units across affected variants</span></div>
    <div class="metric"><b>{table_count} / {table_count}</b><span>Database tables recovered to baseline</span></div>
  </section>
  <section class="screens" aria-label="Actual storefront screenshots">{cards}
  </section>
  <footer>
    <span><strong>Batch controls</strong> &middot; staged failure rolled back &middot; repeat applied zero updates &middot; changed duplicate rejected</span>
    <span><strong>Pixel check</strong> &middot; {changed_pixels:,} changed after update &middot; {restored_pixels} after restore</span>
  </footer>
</main>
</body>
</html>
"""


def build(scratch, output):
    result = json.loads((scratch / "result.json").read_text(encoding="utf-8"))
    if not all(result["checks"].values()) or not result["whole_database"]["backup_matches_restored"]:
        raise ValueError("Passing catalog checks and full database recovery are required")
    result["pixels"] = verify_pixels(scratch)
    output.mkdir(exist_ok=True)
    for phase in STAGES:
        filename = f"{phase}.png"
        with (scratch / filename).open("rb") as raw:
            result["screens"][phase]["image_sha256"] = hashlib.file_digest(raw, "sha256").hexdigest()
        shutil.copyfile(scratch / filename, output / filename)
    (output / "verified.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (output / "review.html").write_text(buyer_html(result), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.scratch, args.output)
