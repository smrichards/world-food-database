#!/usr/bin/env python3
"""world-food-check-v1: decide which records to keep, repair, warn about or refuse.

Input: slim Open Food Facts parquet, optional recovered.parquet (nutrition read from labels) .
Output: products.parquet, one row per scannable barcode, per 100 g or 100 ml. Missing stays NULL, never zero.
Rules: README.md"""
import argparse, os, duckdb
p = argparse.ArgumentParser(); p.add_argument("off"); p.add_argument("out"); p.add_argument("--recovered"); p.add_argument("--also", help="more records with the same column names, such as discontinued products"); p.add_argument("--source", default="off"); p.add_argument("--memory", default="6GB")
a = p.parse_args()
c = duckdb.connect(); c.execute(f"set memory_limit='{a.memory}'; set threads=3; set preserve_insertion_order=false")
c.execute("""create macro gtin_ok(s) as (length(s) between 8 and 14 and
  (10 - list_sum(list_transform(range(1, length(s)), lambda i: cast(substr(s, cast(length(s)-i as int), 1) as int) * (case when i%2=1 then 3 else 1 end))) % 10) % 10
  = cast(right(s,1) as int))""")
# Codes: digits only, right check digit. Leading zeros carry no information, so the key is the number itself.
c.execute(f"""create temp table base as select * from (select *, ltrim(code,'0') bare from (select * from '{a.off}' {f"union all by name select * from '{a.also}'" if a.also else ''})
  where regexp_full_match(code,'[0-9]+') and length(ltrim(code,'0')) between 6 and 14)""")
c.execute("""create temp table valid as select * exclude(bare), cast(bare as ubigint) barcode from base
  where gtin_ok(lpad(bare, cast(greatest(8,length(bare)) as int), '0'))""")
rec = f"left join (select try_cast(ltrim(barcode,'0') as ubigint) barcode, kcal rk, protein rp, carbs rc, fat rf, basis rb, method rm from '{a.recovered}' where method <> 'prepared' qualify row_number() over (partition by try_cast(ltrim(barcode,'0') as ubigint) order by confidence desc nulls last)=1) r using(barcode)" if a.recovered and os.path.exists(a.recovered) else "cross join (select null::double rk, null::double rp, null::double rc, null::double rf, null::varchar rb, null::varchar rm)"
c.execute(f"""create temp table filled as select v.* exclude(kcal,protein,carbs,fat),
  (v.kcal is not null and v.protein is not null and v.carbs is not null and v.fat is not null) as own, rb, rm,
  case when (v.kcal is not null and v.protein is not null and v.carbs is not null and v.fat is not null) then v.kcal else rk end kcal,
  case when (v.kcal is not null and v.protein is not null and v.carbs is not null and v.fat is not null) then v.protein else rp end protein,
  case when (v.kcal is not null and v.protein is not null and v.carbs is not null and v.fat is not null) then v.carbs else rc end carbs,
  case when (v.kcal is not null and v.protein is not null and v.carbs is not null and v.fat is not null) then v.fat else rf end fat
  from valid v {rec}""")
# Energy the label's macros allow. Labels count fibre inside carbohydrate (US) or beside it (EU), and polyols,
# erythritol and alcohol have their own factors, so the honest answer is a range, not one number.
c.execute("""create temp table ranged as select *, coalesce(kj, energy_kj) kjv,
  4*protein + 9*fat + 4*greatest(0, carbs - coalesce(fiber,0) - coalesce(polyols,0) - coalesce(erythritol,0)) as lo,
  4*protein + 9*fat + 4*carbs + 2*coalesce(fiber,0) + 5.53*coalesce(alcohol,0) as hi,
  case when regexp_matches(lower(coalesce(quantity,'')), '[0-9 ](ml|cl|dl|l|lt|ltr|litres?|liters?|fl\\.? ?oz)\\b') then 'ml'
       when regexp_matches(lower(coalesce(quantity,'')), '[0-9 ](g|gr|kg|oz|lb|lbs|grams?)\\b') then 'g'
       when regexp_matches(lower(coalesce(serving_size,'')), '[0-9 ](ml|cl|dl|fl\\.? ?oz)\\b') and not regexp_matches(lower(coalesce(serving_size,'')), '[0-9 ]g\\b') then 'ml'
       else coalesce(rb,'g') end basis,
  regexp_matches(coalesce(categories_tags,''), 'alcoholic-beverages|wines|beers|spirits|liqueurs|ciders') and not regexp_matches(coalesce(categories_tags,''),'non-alcoholic') as boozy,
  regexp_matches(coalesce(categories_tags,''), 'waters|teas|coffees|diet-|sweeteners|salts|spices|beverages|chewing-gum|vinegars|herbs|supplements') as may_be_zero
  from filled where kcal is not null and protein is not null and carbs is not null and fat is not null""")
near = lambda e: f"({e} >= lo - greatest(20, 0.2*lo) and {e} <= hi + greatest(20, 0.2*hi))"
c.execute(f"""create temp table repaired as select * replace(
    case when {near('kcal')} then kcal
         when kcal > 60 and abs(kcal/4.184 - hi) <= greatest(6, 0.06*hi) then kcal/4.184
         when kjv is not null and abs(kjv/4.184 - hi) <= greatest(6, 0.06*hi) then kjv/4.184
         else kcal end as kcal),
    not {near('kcal')} and ((kcal > 60 and abs(kcal/4.184 - hi) <= greatest(6, 0.06*hi)) or (kjv is not null and abs(kjv/4.184 - hi) <= greatest(6, 0.06*hi))) as fixed_energy
  from ranged""")
limit = "case when basis='ml' then 140 else 105 end"
c.execute(f"""create temp table judged as select *, case
    when least(kcal,protein,carbs,fat) < 0 then 'negative value'
    when protein+carbs+fat > {limit} then 'more nutrients than food'
    when kcal > 930 then 'more energy than pure fat'
    when kcal=0 and protein+carbs+fat > 5 then 'no energy but has macros'
    when kcal > 60 and protein+carbs+fat = 0 and not boozy then 'energy but no macros'
    end as refused,
    not {near('kcal')} and not (boozy and kcal > lo - 20) and not (may_be_zero and kcal < 60) as w_energy,
    (coalesce(sugars,0) > carbs + 1 or coalesce(satfat,0) > fat + 1) as w_parts,
    (kcal=0 and protein=0 and carbs=0 and fat=0 and not may_be_zero) as w_zero,
    (barcode between 200000000000 and 299999999999 and false) or (length(barcode::varchar)=13 and left(barcode::varchar,1)='2') or (length(barcode::varchar)=12 and left(barcode::varchar,1) in ('2','4')) as w_store
  from repaired""")
print("refused:", c.execute("select refused,count(*) from judged group by 1 order by 2 desc").fetchall())
safe = lambda k, top: f"case when {k} between 0 and {top} then {k} end"
c.execute(f"""copy (select barcode, coalesce(product_name, generic_name) as name,
    trim(split_part(coalesce(brands, brand_owner, ''), ',', 1)) as brand, countries_tags, categories_tags,
    kcal, protein, carbs, fat, case when satfat<=fat+1 then {safe('satfat',100)} end satfat, case when sugars<=carbs+1 then {safe('sugars',130)} end sugars,
    {safe('fiber',100)} fiber, {safe('coalesce(sodium, salt/2.5)*1000', 40000)} sodium_mg, basis,
    serving_size, case when serving_quantity between 0.1 and 3000 then serving_quantity end serving_quantity,
    coalesce(updated, modified) as updated, coalesce(scans,0) scans, image_nutrition_url,
    case when own then '{a.source}' else '{a.source}-'||rm end source, fixed_energy, w_energy, w_parts, w_zero, w_store,
    (w_energy or w_parts or w_zero)::int flag
  from judged where refused is null and (own or not (w_energy or w_parts or w_zero))
  qualify row_number() over (partition by barcode order by (not (w_energy or w_parts or w_zero)) desc, own desc, (length(ltrim(code,'0'))=length(code) or length(code)=13) desc, coalesce(modified,0) desc)=1
  order by barcode) to '{a.out}' (format parquet, compression zstd)""")
print("codes valid:", c.execute("select count(distinct barcode) from valid").fetchone(), "complete:", c.execute("select count(distinct barcode) from judged").fetchone())
print("kept, flagged, energy, parts, zero, store, fixed:", c.execute(f"select count(*),sum(flag),sum(w_energy::int),sum(w_parts::int),sum(w_zero::int),sum(w_store::int),sum(fixed_energy::int) from '{a.out}'").fetchone())
print("by source:", c.execute(f"select source,count(*),sum(flag) from '{a.out}' group by 1 order by 2 desc").fetchall())
