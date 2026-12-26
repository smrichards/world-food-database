#!/usr/bin/env python3
"""USDA FoodData Central branded foods CSV folder (public domain, CC0) -> parquet, newest record per barcode, per 100 g or ml."""
import sys, duckdb
src, out = sys.argv[1], sys.argv[2]
c = duckdb.connect(); c.execute("set memory_limit='5GB'; set threads=3; set preserve_insertion_order=false")
csv = lambda f: f"read_csv('{src}/{f}', header=true, all_varchar=true, quote='\"', escape='\"', max_line_size=20000000)"
ids = {"kcal": 1008, "kcal_general": 2047, "kcal_specific": 2048, "kj": 1062, "protein": 1003, "fat": 1004, "carbs": 1005, "fiber": 1079, "sugars": 2000, "sugars_nlea": 1063, "satfat": 1258, "sodium_mg": 1093, "alcohol": 1018, "polyols": 1086}
c.execute(f"""create temp table n as select cast(fdc_id as bigint) id, {', '.join(f"max(try_cast(amount as double)) filter(where nutrient_id='{v}') as {k}" for k, v in ids.items())}
  from {csv('food_nutrient.csv')} where nutrient_id in ({','.join(f"'{v}'" for v in ids.values())}) group by 1""")
c.execute(f"""create temp table b as select b.*, f.description from {csv('branded_food.csv')} b left join (select fdc_id, description from {csv('food.csv')}) f using(fdc_id)""")
c.execute(f"""copy (select regexp_replace(gtin_upc,'[^0-9]','','g') as barcode, cast(fdc_id as bigint) fdc_id, description as name, coalesce(nullif(brand_name,''), nullif(brand_owner,'')) as brand, brand_owner,
    coalesce(kcal, kcal_specific, kcal_general) kcal, kj, protein, carbs, fat, fiber, coalesce(sugars, sugars_nlea) sugars, satfat, sodium_mg, alcohol, polyols,
    case when lower(serving_size_unit) in ('ml','mlt') then 'ml' else 'g' end basis, try_cast(serving_size as double) serving_size, serving_size_unit, nullif(household_serving_fulltext,'') serving_text,
    branded_food_category category, preparation_state_code, data_source, market_country, nullif(discontinued_date,'') discontinued, coalesce(try_cast(modified_date as date), try_cast(available_date as date)) updated, package_weight
  from b left join n on n.id=cast(b.fdc_id as bigint) where length(regexp_replace(gtin_upc,'[^0-9]','','g')) between 6 and 14
  qualify row_number() over (partition by ltrim(regexp_replace(gtin_upc,'[^0-9]','','g'),'0') order by (kcal is not null and protein is not null and carbs is not null and fat is not null) desc, try_cast(available_date as date) desc nulls last, cast(fdc_id as bigint) desc)=1)
  to '{out}' (format parquet, compression zstd)""")
print(c.execute(f"select count(*), sum((kcal is not null and protein is not null and carbs is not null and fat is not null)::int) from '{out}'").fetchone())
