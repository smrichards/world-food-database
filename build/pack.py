#!/usr/bin/env python3
"""products.parquet -> one read-only .bwf file (world-food-pack-v1) the phone memory-maps and searches with no network.

Layout, little endian:
  "BWF1" | u32 metaLength | meta JSON (UTF-8) | u32 blockCount | blockCount x (u64 firstBarcode, u64 offset) | blocks
A block is raw DEFLATE (RFC 1951) of columns for up to `blockSize` products in barcode order; offsets count from the
start of the file and a block ends where the next begins (the last at end of file). Inside a block:
  u32 n | u32 rawLength of barcode varints | varints: gap from the previous barcode (first gap is 0 from firstBarcode)
  | 9 x n u16 low bytes then high bytes: kcal, protein, carbs, fat, saturated fat, sugars, fibre (0.1 g; kcal 0.1),
    sodium (mg), serving amount (0.1 g or ml) ; 0xFFFF = not on the label
  | n x u8 flags | n x u8 source | n x u16 day the record last changed (days since 2010-01-01; 0 unknown)
  | names | brands | serving texts: each UTF-8, entries joined by "\\n"
Flags: 1 per 100 ml (else per 100 g), 2 energy disagrees with macros, 4 a part exceeds its whole, 8 all zeros,
       16 shop's own code (another shop may reuse it), 32 energy corrected, 64 read from the label photo or worked out,
       128 unusual for its kind, perhaps one serving"""
import argparse, datetime, html, json, multiprocessing, re, string, struct, zlib
from concurrent.futures import ProcessPoolExecutor
import numpy as np, duckdb
SOURCES = {"off": 0, "off-kj": 1, "off-serving": 2, "off-derived_energy": 3, "off-prepared": 4, "off-ocr_json": 5, "off-ocr_local": 6, "off-direct": 7, "off-older_export": 8, "usda": 9}
CREDITS = {
  "Open Food Facts": {"licence": "ODbL 1.0", "licenceURL": "https://opendatacommons.org/licenses/odbl/1-0/", "credit": "© Open Food Facts contributors", "creditURL": "https://world.openfoodfacts.org"},
  "USDA": {"licence": "CC0 1.0", "licenceURL": "https://creativecommons.org/publicdomain/zero/1.0/", "credit": "USDA FoodData Central", "creditURL": "https://fdc.nal.usda.gov"}}
COLUMNS = ["kcal", "protein", "carbs", "fat", "satfat", "sugars", "fiber", "sodium_mg", "serving_quantity"]
def text(value, limit):
    if not value: return ""
    value = re.sub(r"[\x00-\x1f\x7f\u2028\u2029]+|\s+", " ", html.unescape(html.unescape(value))).strip()
    if len(value) > 5 and value.isupper(): value = string.capwords(value)  # USDA names are in capitals
    return value if len(value) <= limit else value[:limit-1].rstrip() + "…"
def varints(values):
    out = bytearray()
    for v in values:
        while v > 127: out.append(v & 127 | 128); v >>= 7
        out.append(v)
    return bytes(out)
def quantise(column, scale):
    a = np.array([np.nan if v is None else v for v in column], dtype=float) * scale
    return np.where(np.isnan(a) | (a < 0) | (np.rint(a) > 65534), 65535, np.rint(np.nan_to_num(a))).astype("<u2")
def block(rows):
    codes = rows["barcode"]; n = len(codes)
    gaps = varints([0] + [b - a for a, b in zip(codes, codes[1:])])
    out = [struct.pack("<II", n, len(gaps)), gaps]
    for k in COLUMNS:
        q = quantise(rows[k], 1 if k == "sodium_mg" else 10).view("u1")
        out += [q[0::2].tobytes(), q[1::2].tobytes()]
    flags = [(b == "ml") | e << 1 | pt << 2 | z << 3 | s << 4 | bool(f) << 5 | src.startswith("off-") << 6 | bool(dbt) << 7 for b, e, pt, z, s, f, src, dbt in
             zip(rows["basis"], rows["w_energy"], rows["w_parts"], rows["w_zero"], rows["w_store"], rows["fixed_energy"], rows["source"], rows["doubt"])]
    out += [bytes(flags), bytes(SOURCES[s] for s in rows["source"])]
    days = np.array([0 if not u else max(0, min(65535, int(u / 86400) - 14610)) for u in rows["updated"]], dtype="<u2").view("u1")
    out += [days[0::2].tobytes(), days[1::2].tobytes()]
    for k, limit in (("name", 90), ("brand", 40), ("serving_size", 48)):
        out.append("\n".join(text(v, limit) for v in rows[k]).encode() + b"\n")
    z = zlib.compressobj(9, zlib.DEFLATED, -15, 9); raw = b"".join(out)
    return codes[0], z.compress(raw) + z.flush(), len(raw)
def write(path, blocks, meta):
    head = json.dumps(meta, ensure_ascii=False, sort_keys=True).encode()
    at = 4 + 4 + len(head) + 4 + 16 * len(blocks); index = bytearray()
    for first, data, _ in blocks: index += struct.pack("<QQ", first, at); at += len(data)
    with open(path, "wb") as f:
        f.write(b"BWF1" + struct.pack("<I", len(head)) + head + struct.pack("<I", len(blocks)) + index)
        for _, data, _ in blocks: f.write(data)
    return at
def read_meta(path):
    with open(path, "rb") as f: return json.loads(f.read(struct.unpack("<4sI", f.read(8))[1]))
def build(products, out, where="true", block_size=1024, layer="Open Food Facts", date=None, workers=3, limit=None, extra=None):
    con = duckdb.connect(); con.execute("set threads=2")
    names = ["barcode", "name", "brand", "serving_size", "basis", "source", "updated", "fixed_energy", "w_energy", "w_parts", "w_zero", "w_store", "doubt"] + COLUMNS
    cur = con.execute(f"select {','.join(n for n in names if n != "doubt" and n not in COLUMNS)}, (coalesce(w_serving,false) or coalesce(w_photo,false) or coalesce(w_total,false)) as doubt, {','.join(COLUMNS)} from '{products}' where {where} order by barcode" + (f" limit {limit}" if limit else ""))
    def chunks():
        while rows := cur.fetchmany(block_size): yield dict(zip(names, map(list, zip(*rows))))
    count = 0; blocks = []
    # Same way of starting helpers on every Python version and system.
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        pending = []
        def drain(n):
            while len(pending) > n: blocks.append(pending.pop(0).result())
        for ch in chunks(): count += len(ch["barcode"]); pending.append(pool.submit(block, ch)); drain(24)
        drain(0)
    meta = {"format": "world-food-pack-v1", "check": "world-food-check-v3", "layer": layer, "products": count, "blockSize": block_size,
            "date": date or datetime.date.today().isoformat(), **CREDITS[layer]} | (extra or {})
    return count, write(out, blocks, meta)
if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("products"); p.add_argument("out"); p.add_argument("--where", default="true")
    p.add_argument("--block", type=int, default=1024); p.add_argument("--date"); p.add_argument("--layer", default="Open Food Facts"); p.add_argument("--limit", type=int); a = p.parse_args()
    n, size = build(a.products, a.out, a.where, a.block, a.layer, date=a.date, limit=a.limit); print(f"{n:,} products, {size/1e6:.1f} MB -> {a.out}")
