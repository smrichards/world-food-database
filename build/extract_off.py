#!/usr/bin/env python3
"""Open Food Facts CSV dump (ODbL) -> a slim parquet with only the columns the pack needs.
`cut` drops the ~180 unused columns first, so the parse is quick and small. Every column is read as text and
converted here: one malformed value never shifts or drops others."""
import os, subprocess, sys, tempfile, duckdb
src, out = sys.argv[1], sys.argv[2]
num = {"kcal":"energy-kcal_100g","kj":"energy-kj_100g","energy_kj":"energy_100g","protein":"proteins_100g",
       "carbs":"carbohydrates_100g","carbs_total":"carbohydrates-total_100g","fat":"fat_100g","satfat":"saturated-fat_100g",
       "sugars":"sugars_100g","fiber":"fiber_100g","salt":"salt_100g","sodium":"sodium_100g","polyols":"polyols_100g",
       "erythritol":"erythritol_100g","alcohol":"alcohol_100g","serving_quantity":"serving_quantity",
       "scans":"unique_scans_n","modified":"last_modified_t","updated":"last_updated_t"}
text = ["code","product_name","generic_name","quantity","brands","brand_owner","owner","countries_tags","categories_tags",
        "serving_size","no_nutrition_data","data_quality_errors_tags","image_nutrition_url"]
header = subprocess.run(f"zcat '{src}' | head -1", shell=True, capture_output=True, text=True).stdout.rstrip("\n").split("\t")
missing = [c for c in text + list(num.values()) if c not in header]
if missing: sys.exit(f"The dump changed shape, columns missing: {missing}")
picked = sorted(header.index(c) for c in text + list(num.values()))
names = [header[i] for i in picked]
slim = os.path.join(os.path.dirname(os.path.abspath(out)), "slim.tsv")
subprocess.run(["bash", "-c", f"set -o pipefail; zcat '{src}' | cut -f {','.join(str(i+1) for i in picked)} | tail -n +2 > '{slim}'"], check=True)
con = duckdb.connect(); con.execute("set memory_limit='6GB'; set preserve_insertion_order=false")
cols = ", ".join([f'nullif(trim("{c}"),\'\') as {c}' for c in text] + [f'try_cast("{c}" as double) as {k}' for k, c in num.items()])
schema = "{" + ",".join(f"'{n}':'VARCHAR'" for n in names) + "}"
con.execute(f"""copy (select {cols} from read_csv('{slim}', delim='\t', header=false, columns={schema}, auto_detect=false,
  quote='', escape='', max_line_size=8000000, null_padding=false, ignore_errors=true)) to '{out}' (format parquet, compression zstd)""")
os.remove(slim)
print(con.execute(f"select count(*), count(distinct code), count(kcal), sum((kcal is not null and protein is not null and carbs is not null and fat is not null)::int) from '{out}'").fetchall())
