#!/usr/bin/env python3
"""world-food-check-v3: decide which records to keep, repair, warn about or refuse.

Input: slim Open Food Facts parquet; optional recovered.parquet (nutrition read from labels for records without any),
optional photo readings (one row per photo or per barcode: the product's own nutrition photo read by OCR) and optional
USDA parquet (only used to list barcodes; its values are never mixed in).
Output: products.parquet, one row per scannable barcode, per 100 g or 100 ml. Missing stays NULL, never zero.

What v2 learned from labels read by eye and ~40,000 photo readings:
 - Open Food Facts' energy-kj column is usually computed from the macros, so it cannot confirm them (v1 did that).
 - A label whose energy does not fit its macros is about as often a printed label quirk as a typing error.
 - All-zero records are nearly always true (water, tea, spices, tiny servings).
 - The strongest evidence is the newest nutrition photo of the product itself."""
import argparse, os, duckdb
p = argparse.ArgumentParser(); p.add_argument("off"); p.add_argument("out"); p.add_argument("--recovered"); p.add_argument("--also", help="more records with the same column names, such as discontinued products"); p.add_argument("--source", default="off")
p.add_argument("--photos", action="append", default=[], help="photo readings parquet; may be repeated, the newest photo wins")
p.add_argument("--usda", help="USDA parquet by barcode"); p.add_argument("--usda-out", help="write barcodes the USDA layer should answer")
p.add_argument("--memory", default="6GB"); p.add_argument("--threads", type=int, default=3); p.add_argument("--judged", help="also write every judged record, refused ones included")
a = p.parse_args()
c = duckdb.connect(); c.execute(f"set memory_limit='{a.memory}'; set threads={a.threads}; set preserve_insertion_order=false")
c.execute("""create macro gtin_ok(s) as (length(s) between 8 and 14 and
  (10 - list_sum(list_transform(range(1, length(s)), lambda i: cast(substr(s, cast(length(s)-i as int), 1) as int) * (case when i%2=1 then 3 else 1 end))) % 10) % 10
  = cast(right(s,1) as int))""")
c.execute("create macro near(x, y, unit) as abs(x-y) <= greatest(unit, 0.1*y)")
# Codes: digits only, right check digit. Leading zeros carry no information, so the key is the number itself.
c.execute(f"""create temp table base as select * from (select *, ltrim(code,'0') bare from (select * from '{a.off}' {f"union all by name select * from '{a.also}'" if a.also else ''})
  where regexp_full_match(code,'[0-9]+') and length(ltrim(code,'0')) between 6 and 14)""")
c.execute("""create temp table valid as select * exclude(bare), cast(bare as ubigint) barcode from base
  where gtin_ok(lpad(bare, cast(greatest(8,length(bare)) as int), '0'))""")
rec = f"left join (select try_cast(ltrim(barcode,'0') as ubigint) barcode, kcal rk, protein rp, carbs rc, fat rf, basis rb, method rm from '{a.recovered}' where method <> 'prepared' qualify row_number() over (partition by try_cast(ltrim(barcode,'0') as ubigint) order by confidence desc nulls last)=1) r using(barcode)" if a.recovered and os.path.exists(a.recovered) else "cross join (select null::double rk, null::double rp, null::double rc, null::double rf, null::varchar rb, null::varchar rm)"
full = "(v.kcal is not null and v.protein is not null and v.carbs is not null and v.fat is not null)"
c.execute(f"""create temp table filled as select v.* exclude(kcal,protein,carbs,fat), {full} as own, rb, rm,
  case when {full} then v.kcal else rk end kcal, case when {full} then v.protein else rp end protein,
  case when {full} then v.carbs else rc end carbs, case when {full} then v.fat else rf end fat from valid v {rec}""")

# --- newest usable photo reading per barcode -------------------------------------------------------------------------
c.execute("create temp table photo(barcode ubigint, pk double, pp double, pc double, pf double, pb varchar, pt bigint, psure boolean, pprep boolean, ps double)")
for f in a.photos:
    have = {r[0] for r in c.execute(f"describe select * from '{f}'").fetchall()}
    col = lambda n, d: n if n in have else d
    c.execute(f"""insert into photo select try_cast(ltrim(barcode::varchar,'0') as ubigint), kcal, protein, carbs, fat, {col('basis','null')}, {col('photo_uploaded','null')}::bigint,
      {col('confidence','0.95')} >= 0.93 and {col('evidence',"''")} not in ('first_column','100_and_serving','serving_only','us_first_column'), coalesce({col('prepared','false')}, false),
      case when {col('evidence',"''")} like 'us%' then {col('serving','null')}::double end
      from '{f}' where kcal is not null and protein is not null and carbs is not null and fat is not null""")
c.execute("create temp table newest as select * from photo qualify row_number() over (partition by barcode order by pt desc nulls last, psure desc)=1")

# --- energy the label's macros allow ----------------------------------------------------------------------------------
# Labels count fibre inside carbohydrate (US) or beside it (EU), and polyols, erythritol and alcohol have their own
# factors, so the honest answer is a range, not one number.
c.execute("""create temp table ranged as select f.* exclude(kcal), kcal as kcal_raw, coalesce(kj, energy_kj) kjv, n.* exclude(barcode),
  4*protein + 9*fat + 4*greatest(0, carbs - coalesce(fiber,0) - coalesce(polyols,0) - coalesce(erythritol,0)) as lo,
  4*protein + 9*fat + 4*carbs + 2*coalesce(fiber,0) + 5.53*coalesce(alcohol,0) as hi,
  17*protein + 17*greatest(0,carbs-coalesce(polyols,0)) + 37*fat + 8*coalesce(fiber,0) + 10*coalesce(polyols,0) + 29*coalesce(alcohol,0) as kj_macros,
  case when regexp_matches(lower(coalesce(quantity,'')), '[0-9 ](ml|cl|dl|l|lt|ltr|litres?|liters?|fl\\.? ?oz)\\b') then 'ml'
       when regexp_matches(lower(coalesce(quantity,'')), '[0-9 ](g|gr|kg|oz|lb|lbs|grams?)\\b') then 'g'
       when regexp_matches(lower(coalesce(serving_size,'')), '[0-9 ](ml|cl|dl|fl\\.? ?oz)\\b') and not regexp_matches(lower(coalesce(serving_size,'')), '[0-9 ]g\\b') then 'ml'
       else coalesce(rb,'g') end basis,
  regexp_matches(coalesce(categories_tags,''), 'alcoholic-beverages|wines|beers|spirits|liqueurs|ciders') and not regexp_matches(coalesce(categories_tags,''),'non-alcoholic') as boozy,
  regexp_matches(coalesce(categories_tags,'') || ' ' || lower(coalesce(product_name,'')), 'sweetener|stevia|erythrit|monk.?fruit|allulose|xylit|konjac|shirataki|sugar.?free|\\bzero|\\bteas?\\b|\\bthé|\\btee\\b|infusion|coffee|café|kaffee|water|\\beau|sauce|vinegar|vinaigre|mustard|spice|season|garlic|pepper|pickle|relish|\\bsalt|herb|supplement|vitamin|electrolyte|chewing-gum') as low_energy_kind,
  regexp_matches(coalesce(categories_tags,'') || ' ' || lower(coalesce(product_name,'')), 'pasta|spaghetti|penne|noodle|nouille|lasagn|\\brice|\\briz|couscous|semoule|quinoa|lentil|bulgur|oat|porridge|soup|flour|farine') as cooked_kind
  from filled f left join newest n using(barcode) where kcal is not null and protein is not null and carbs is not null and fat is not null""")
fits = lambda e: f"({e} >= lo - greatest(20, 0.2*lo) and {e} <= hi + greatest(20, 0.2*hi))"
exact = lambda e: f"abs({e} - hi) <= greatest(6, 0.06*hi)"
# A kJ value somebody typed, not one Open Food Facts computed from the macros (it does so with or without the fibre).
own_kj = "(kjv is not null and abs(kjv - kj_macros) > 1 + 0.004*kjv and abs(kjv - kj_macros + 8*coalesce(fiber,0)) > 1 + 0.004*kjv)"
# Usual energy of the product's own kind: the narrowest of its categories, from records whose energy is coherent.
c.execute(f"""create temp table tag as select tag, quantile_cont(kcal_raw,[0.05,0.5,0.95]) q from (select unnest(string_split(categories_tags,',')) tag, kcal_raw from ranged
     where categories_tags is not null and {fits('kcal_raw')} and protein+carbs+fat between 0.1 and 105) where tag like 'en:%' group by tag having count(*) >= 150""")
c.execute("""create temp table kind as select barcode, arg_min(q, q[3]-q[1]) q from (select barcode, unnest(string_split(categories_tags,',')) tag from ranged where categories_tags is not null
     and (not (kcal_raw >= lo - greatest(20, 0.2*lo) and kcal_raw <= hi + greatest(20, 0.2*hi)) or pk is not null or serving_quantity between 3 and 80 or kcal_raw = 0)) join tag using(tag) group by barcode""")
usual = "coalesce(kcal_raw between greatest(1, 0.8*q[1]) and 1.2*q[3], false)"
# Every repair needs a mechanism that explains the wrong number: kJ typed as kcal, a typed kJ that fits, a slipped decimal,
# or energy left at (almost) zero. Otherwise the label's own number stays.
c.execute(f"""create temp table energy as select *, case when {fits('kcal_raw')} then null
     when kcal_raw > 60 and {exact('kcal_raw/4.184')} then 'kJ typed as kcal'
     when {usual} and not ({exact('kcal_raw/4.184')}) and not ({own_kj} and {exact('kjv/4.184')}) then null   -- the energy suits the food, so a macro is the likelier error
     when {own_kj} and hi > 15 and {exact('kjv/4.184')} and (kcal_raw*4.184/kjv > 2 or kcal_raw*4.184/kjv < 0.5) then 'label kJ'
     when hi > 15 and ({exact('kcal_raw/10')} or {exact('kcal_raw*10')}) then 'decimal slip'
     when kcal_raw < 0.35*lo and lo > 40 and protein+carbs+fat <= 105 and not (kcal_raw = 0 and low_energy_kind and protein+fat < 2) then 'estimated from macros' end efix, q from ranged left join kind using(barcode)""")
c.execute(f"""create temp table own_kcal as select *, case efix when 'kJ typed as kcal' then kcal_raw/4.184 when 'label kJ' then kjv/4.184
     when 'decimal slip' then case when {exact('kcal_raw/10')} then kcal_raw/10 else kcal_raw*10 end when 'estimated from macros' then (lo+hi)/2 else kcal_raw end as kcal from energy""")

# --- stored values against the photo ---------------------------------------------------------------------------------
# US labels round per serving (5-10 kcal, 0.5 g), which is a lot per 100 g when the serving is small.
kcal_step, gram_step = "greatest(15, coalesce(case when pk*ps/100 > 50 then 5.5 else 3 end*100/ps, 0))", "greatest(1.5, coalesce(55/ps, 0))"
same = lambda k: f"(near({k},pk,{kcal_step}) and near(protein,pp,{gram_step}) and near(carbs,pc,{gram_step}) and near(fat,pf,{gram_step}))"
year = lambda y: f"coalesce(pt,0) >= epoch(date '{y}-01-01')"
c.execute(f"""create temp table seen as select *, {same('kcal_raw')} as ph_raw, {same('kcal')} as ph_fixed,
     (near(protein,pp,1.5)::int + near(carbs,pc,1.5)::int + near(fat,pf,1.5)::int) as ph_macros,
     abs(kcal - (lo+hi)/2) as off_stored, abs(pk - (4*pp+4*pc+9*pf)) as off_photo,
     case when kcal > 5 and pk > 5 then kcal/pk end as k from own_kcal""")
prop = """(k is not null and abs(k-1) > 0.12 and abs(protein-k*pp) <= greatest(0.7*greatest(1,k), 0.08*k*pp) and abs(carbs-k*pc) <= greatest(0.7*greatest(1,k), 0.08*k*pc)
     and abs(fat-k*pf) <= greatest(0.7*greatest(1,k), 0.08*k*pf))"""
c.execute(f"""create temp table decided as select *, {prop} as scaled, case
     when pk is null then 'no photo'
     when ph_raw then 'photo agrees'
     when ph_fixed then 'photo agrees with repair'
     when not psure then 'photo unsure'
     when pprep then 'photo shows prepared food'
     -- the photo's serving and the record's differ: one of them is misread, so only a clear category verdict could tell
     when ps is not null and serving_quantity > 0 and greatest(ps/serving_quantity, serving_quantity/ps) > 1.3 and k > 1.3 then 'photo unsure'
     -- one macro differs but energy agrees: a misread row (salt read as protein) leaves the photo's own sum worse than the record's
     when ph_macros = 2 and near(kcal,pk,15) and off_stored <= off_photo then 'photo misread'
     when {prop} and k > 1 and {usual} and pk < 0.6*q[1] then 'photo misread'
     -- the reader is wrong in about one disagreement in six, so a reading that does not suit the food never replaces one that does
     when {usual} and {fits('kcal')} and not coalesce(pk between 0.8*q[1] and 1.2*q[3], true) then 'photo unsure'
     when {prop} and k < 1 then 'photo: scaled'
     when {prop} and (pprep or cooked_kind) and not coalesce(serving_quantity > 0 and (abs(k*serving_quantity/100-1) < 0.06 or abs(k*100/serving_quantity-1) < 0.06), false) then 'photo shows prepared food'
     when {prop} then 'photo: scaled'
     -- everything matches except one nutrient the photo gives as zero: a row the reader lost, not a new recipe
     when ph_macros = 2 and near(kcal,pk,15) and ((pp=0 and protein>1.5) or (pc=0 and carbs>1.5) or (pf=0 and fat>1.5)) then 'photo misread'
     when owner is not null and not {year(2021)} then 'older photo'
     -- USDA backs a photo from before 2020 less often than a record that makes sense (21 to 36), and newer photos more often (3 to 1 where USDA is newer still)
     when not {year(2018)} or (not {year(2020)} and {fits('kcal_raw')}) then 'older photo'
     else 'photo: other values' end as photo from seen""")
c.execute("""create temp table repaired as select * replace(
     case when photo like 'photo:%' then pk when photo='photo agrees' then kcal_raw else kcal end as kcal,
     case when photo like 'photo:%' then pp else protein end as protein, case when photo like 'photo:%' then pc else carbs end as carbs, case when photo like 'photo:%' then pf else fat end as fat,
     case when photo='photo: scaled' then satfat/k else satfat end as satfat, case when photo='photo: scaled' then sugars/k else sugars end as sugars,
     case when photo='photo: scaled' then fiber/k else fiber end as fiber, case when photo='photo: scaled' then sodium/k else sodium end as sodium, case when photo='photo: scaled' then salt/k else salt end as salt),
     photo like 'photo:%' as fixed_photo, efix is not null and photo not like 'photo:%' and photo <> 'photo agrees' as fixed_energy,
     photo like 'photo:%' or photo like 'photo agrees%' as proven from decided""")

# Small servings round: at 15 g, three nutrients rounded to 1 g can sum to 110 per 100 g.
limit = "(case when basis='ml' then 140 else 105 end + case when serving_quantity between 3 and 30 then least(15, 100/serving_quantity) else 0 end)"
gap = "case when kcal > hi then (kcal-hi)/greatest(kcal,1) else (lo-kcal)/greatest(hi,1) end"
c.execute(f"""create temp table judged as select r.*, case
    when least(kcal,protein,carbs,fat) < 0 then 'negative value'
    when protein+carbs+fat > {limit} and not (protein+carbs+fat <= 120 and {fits('kcal')}) then 'more nutrients than food'
    when kcal > 930 and not (fat >= 85 and kcal <= 1010) then 'more energy than pure fat'
    end as refused,
    not proven and not boozy and coalesce(efix,'') <> 'kJ typed as kcal' and coalesce(efix,'') <> 'label kJ' and not {fits('kcal')} and {gap} > 0.7 and not (low_energy_kind and kcal < 60) and not (basis='ml' and kcal > hi and kcal <= 80) and protein+carbs+fat > 0 as w_energy,
    -- energy alone, or slightly more nutrients than food: tiny servings print this truthfully often enough that it must not be refused
    not proven and not boozy and ((kcal > 60 and protein+carbs+fat = 0) or (protein+carbs+fat > {limit} and basis='g')) as w_total,
    -- information only, not a warning: energy was repaired and the category cannot confirm it. The result is still right more often than not
    not proven and efix in ('estimated from macros','decimal slip') and not coalesce(kcal between q[1] and q[3], false) as w_repair,
    -- a part bigger than its whole only matters when the whole looks too small for the energy
    not proven and ((coalesce(sugars,0) > carbs + 2 and kcal > hi + greatest(20, 0.2*hi)) or (coalesce(satfat,0) > fat + 2 and kcal > hi + greatest(20, 0.2*hi))) as w_parts,
    not proven and kcal=0 and protein=0 and carbs=0 and fat=0 and coalesce(q[1] > 60, false) and not low_energy_kind as w_zero,
    coalesce(not proven and kcal > 0 and serving_quantity between 3 and 80 and kcal < 0.6*q[1] and kcal*100/serving_quantity between q[1] and q[3], false) as w_serving,
    photo in ('older photo','photo unsure') and abs(kcal_raw-pk) > greatest(20, 0.2*pk) as w_photo,
    (length(barcode::varchar)=13 and left(barcode::varchar,1)='2') or (length(barcode::varchar)=12 and left(barcode::varchar,1) in ('2','4')) as w_store
  from repaired r""")
c.execute("create temp table final as select *, (w_energy or w_total or w_parts or w_zero or w_serving or w_photo)::int flag from judged")
print("refused:", c.execute("select refused,count(*) from final group by 1 order by 2 desc").fetchall())
order = "partition by barcode order by (refused is null) desc, flag, own desc, (length(ltrim(code,'0'))=length(code) or length(code)=13) desc, coalesce(modified,0) desc"
safe = lambda k, top: f"case when {k} between 0 and {top} then {k} end"
c.execute(f"""copy (select barcode, coalesce(product_name, generic_name) as name,
    trim(split_part(coalesce(brands, brand_owner, ''), ',', 1)) as brand, countries_tags, categories_tags,
    least(kcal, 900) as kcal, least(protein, 100) as protein, case when basis='g' then least(carbs, 100) else carbs end as carbs, least(fat, 100) as fat,
    case when satfat<=fat+1 then {safe('satfat',100)} end satfat, case when sugars<=carbs+1 then {safe('sugars',130)} end sugars,
    {safe('fiber',100)} fiber, {safe('coalesce(sodium, salt/2.5)*1000', 40000)} sodium_mg, basis,
    serving_size, case when serving_quantity between 0.1 and 3000 then serving_quantity end serving_quantity,
    coalesce(updated, modified) as updated, coalesce(scans,0) scans, image_nutrition_url,
    case when own and fixed_photo then '{a.source}-ocr_json' when own then '{a.source}' else '{a.source}-'||rm end source, fixed_energy, w_energy, w_parts, w_zero, w_store, flag,
    fixed_photo, w_serving, w_photo, w_total, w_repair, case when fixed_photo then photo when fixed_energy then efix end as repair, photo
  from final where refused is null and (own or (flag=0 and not coalesce(w_repair, false))) qualify row_number() over ({order})=1 order by barcode) to '{a.out}' (format parquet, compression zstd)""")
if a.judged:
    c.execute(f"copy (select * exclude(pb) from final qualify row_number() over ({order})=1) to '{a.judged}' (format parquet, compression zstd)")
print("codes valid:", c.execute("select count(distinct barcode) from valid").fetchone(), "complete:", c.execute("select count(distinct barcode) from judged").fetchone())
print("kept, flagged, energy, parts, zero, serving, photo, store, fixed energy, fixed photo:", c.execute(f"select count(*),sum(flag),sum(w_energy::int),sum(w_parts::int),sum(w_zero::int),sum(w_serving::int),sum(w_photo::int),sum(w_store::int),sum(fixed_energy::int),sum(fixed_photo::int) from '{a.out}'").fetchone())
print("repairs:", c.execute(f"select repair,count(*) from '{a.out}' group by 1 order by 2 desc").fetchall())
print("photo:", c.execute(f"select photo,count(*) from '{a.out}' group by 1 order by 2 desc").fetchall())
print("by source:", c.execute(f"select source,count(*),sum(flag) from '{a.out}' group by 1 order by 2 desc").fetchall())
if a.usda and a.usda_out:
    # Where the two disagree a label photo backs either side about equally, so USDA answers only when OFF has nothing usable,
    # is flagged, or the photo reading contradicts OFF and matches USDA.
    c.execute(f"""create temp table us as select try_cast(ltrim(barcode,'0') as ubigint) barcode, kcal uk, protein up, carbs uc, fat uf from '{a.usda}'
      where kcal is not null and protein is not null and carbs is not null and fat is not null and coalesce(preparation_state_code,'') <> 'PREPARED' qualify row_number() over (partition by try_cast(ltrim(barcode,'0') as ubigint) order by updated desc)=1""")
    c.execute(f"""copy (select barcode, case when refused is not null then 'refused' when flag=1 then 'flagged' when w_repair and not fixed_photo then 'repaired energy' else 'photo backs USDA' end why from (select * from final qualify row_number() over ({order})=1) join us using(barcode)
      where refused is not null or ((flag=1 or w_repair) and not (near(uk,kcal,15) and near(up,protein,1.5) and near(uc,carbs,1.5) and near(uf,fat,1.5)))
        or (fixed_photo and near(uk,pk,15) and near(up,pp,1.5) and near(uc,pc,1.5) and near(uf,pf,1.5))) to '{a.usda_out}' (format parquet)""")
    print("usda answers:", c.execute(f"select why,count(*) from '{a.usda_out}' group by 1").fetchall())
