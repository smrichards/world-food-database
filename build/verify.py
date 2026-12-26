#!/usr/bin/env python3
"""Read a finished .bwf back and compare every product with products.parquet. Exit 1 on any difference."""
import json, struct, sys, zlib, numpy as np, duckdb
d = open(sys.argv[1], "rb").read(); m = struct.unpack_from("<I", d, 4)[0]; meta = json.loads(d[8:8+m]); at = 8+m; n = struct.unpack_from("<I", d, at)[0]; at += 4
idx = [struct.unpack_from("<QQ", d, at+16*i) for i in range(n)] + [(0, len(d))]
codes, cols, names = [], [], []
for i in range(n):
    u = zlib.decompress(d[idx[i][1]:idx[i+1][1]], -15); k, g = struct.unpack_from("<II", u); p = 8; c = idx[i][0]
    for _ in range(k):
        s = x = 0
        while True:
            b = u[p]; p += 1; x |= (b & 127) << s; s += 7
            if b < 128: break
        c += x; codes.append(c)
    assert p == 8+g
    a = np.frombuffer(u, "u1", 18*k, p).reshape(9, 2, k).astype("u2"); cols.append(a[:, 0] | a[:, 1] << 8); p += 18*k + 4*k
    t = u[p:].decode().split("\n"); assert len(t) == 3*k+1; names += t[:k]
A = np.concatenate(cols, 1); con = duckdb.connect()
r = con.execute(f"select barcode, kcal, protein, carbs, fat, satfat, sugars, fiber, sodium_mg, serving_quantity from '{sys.argv[2]}' order by barcode").fetchnumpy()
bad = int((np.array(codes, "u8") != r["barcode"]).sum()) if len(codes) == len(r["barcode"]) else -1
for j, key in enumerate(["kcal", "protein", "carbs", "fat", "satfat", "sugars", "fiber", "sodium_mg", "serving_quantity"]):
    v = np.ma.filled(np.ma.asarray(r[key], float), np.nan); scale = 1 if key == "sodium_mg" else 10
    miss = np.isnan(v); bad += int((miss != (A[j] == 65535)).sum()) + int((np.abs(A[j][~miss]/scale - v[~miss]) > 0.501/scale).sum())
print(f"{len(codes):,} products read back, {bad} differences, {sum(1 for x in names if not x):,} without a name"); sys.exit(bad != 0)
