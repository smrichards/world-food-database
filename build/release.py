#!/usr/bin/env python3
"""Weekly release (world-food-release-v1): a full pack now and then, and a small delta against it in between.

release.py products.parquet OUT --url https://host/path/ [--base old_base.parquet --base-sha SHA --base-entry manifest.json]
Without --base: writes the full pack and a manifest. With --base: writes a cumulative delta (new and changed products as a
normal .bwf, plus `removed` barcodes in its meta) and a manifest that still points at the old full pack.
Safety: refuses to release when products fall by more than 2% or more than 15% of records change at once."""
import argparse, datetime, hashlib, json, os, sys
import duckdb, pack
def main():
    p = argparse.ArgumentParser(); p.add_argument("products"); p.add_argument("out"); p.add_argument("--url", required=True); p.add_argument("--date", default=datetime.date.today().isoformat())
    p.add_argument("--base"); p.add_argument("--base-manifest"); p.add_argument("--usda", help="finished USDA pack to list in the manifest"); p.add_argument("--force", action="store_true"); a = p.parse_args()
    os.makedirs(a.out, exist_ok=True)
    sha = lambda f: hashlib.sha256(open(f, "rb").read()).hexdigest()
    def entry(path, products): return {"url": a.url + os.path.basename(path), "size": os.path.getsize(path), "sha256": sha(path), "products": products, "date": a.date}
    con = duckdb.connect(); con.execute("set threads=2; set memory_limit='4GB'")
    total = con.execute(f"select count(*) from '{a.products}'").fetchone()[0]
    manifest = {"format": "world-food-release-v1", "date": a.date, "products": total}
    if not a.base:
        path = os.path.join(a.out, f"world-{a.date}.bwf"); n, _ = pack.build(a.products, path, date=a.date); manifest["base"] = entry(path, n)
    else:
        old = json.load(open(a.base_manifest)); before = con.execute(f"select count(*) from '{a.base}'").fetchone()[0]
        # Compare what the pack stores, so an edit that changes nothing on the phone costs nothing.
        shown = "round(kcal,1), round(protein,1), round(carbs,1), round(fat,1), round(satfat,1), round(sugars,1), round(fiber,1), round(sodium_mg), round(serving_quantity,1), basis, name, brand, serving_size, w_energy, w_parts, w_zero, w_store, w_serving, w_photo, w_total, fixed_energy, source"
        changed = os.path.join(a.out, "changed.parquet")
        con.execute(f"""copy (with o as (select barcode, hash({shown}) h from '{a.base}') select n.* from (select *, hash({shown}) h from '{a.products}') n
            left join o using(barcode) where o.h is null or o.h <> n.h) to '{changed}' (format parquet)""")
        removed = [r[0] for r in con.execute(f"select barcode from '{a.base}' anti join '{a.products}' using(barcode) order by 1").fetchall()]
        count = con.execute(f"select count(*) from '{changed}'").fetchone()[0]
        if not a.force and (total < before * 0.98 or count > before * 0.15): sys.exit(f"Refused: {before:,} -> {total:,} products, {count:,} changed. Check the source, or publish a new full pack.")
        path = os.path.join(a.out, f"world-{a.date}-delta.bwf")
        pack.build(changed, path, date=a.date, extra={"baseSHA256": old["base"]["sha256"], "removed": removed}); os.remove(changed)
        manifest |= {"base": old["base"], "delta": entry(path, count) | {"baseSHA256": old["base"]["sha256"], "removed": len(removed)}}
    if a.usda: manifest["usda"] = entry(a.usda, pack.read_meta(a.usda)["products"])
    json.dump(manifest, open(os.path.join(a.out, "manifest.json"), "w"), indent=1); print(json.dumps(manifest, indent=1))

if __name__ == "__main__": main()
