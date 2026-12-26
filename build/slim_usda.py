#!/usr/bin/env python3
"""usda.parquet -> the slim columns clean.py reads, so both layers pass exactly the same checks. Prepared-food records are left out."""
import sys, duckdb
duckdb.sql(f"""copy (select barcode code, case when contains(array_to_string(string_split(name,', ')[:-2],', '), string_split(name,', ')[-1]) then array_to_string(string_split(name,', ')[:-2],', ') else name end product_name, null::varchar generic_name, case basis when 'ml' then '100 ml' else '100 g' end quantity, brand brands, brand_owner, null::varchar as owner,
  'en:united-states' countries_tags, 'en:'||lower(replace(category,' ','-')) categories_tags,
  case when regexp_matches(lower(serving_text), '[0-9] ?(g|ml|grm|gm)\\b') then serving_text else coalesce(serving_text || ' (' || printf('%g', serving_size) || ' ' || basis || ')', printf('%g', serving_size) || ' ' || basis) end serving_size,
  null::varchar no_nutrition_data, null::varchar data_quality_errors_tags, 'https://fdc.nal.usda.gov/food-details/'||fdc_id||'/nutrients' image_nutrition_url,
  kcal, kj, null::double energy_kj, protein, carbs, null::double carbs_total, fat, satfat, sugars, fiber, null::double salt, sodium_mg/1000 sodium, polyols, null::double erythritol, null::double alcohol,
  serving_size serving_quantity, 0::double scans, epoch(updated::timestamp) modified, epoch(updated::timestamp) updated
  from '{sys.argv[1]}' where coalesce(preparation_state_code,'') <> 'PREPARED') to '{sys.argv[2]}' (format parquet)""")
