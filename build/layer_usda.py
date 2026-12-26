#!/usr/bin/env python3
"""Keep in the USDA layer only what adds something: barcodes the Open Food Facts layer lacks, or holds only with a warning."""
import sys, duckdb
duckdb.sql(f"copy (select u.* from '{sys.argv[1]}' u left join (select barcode, flag from '{sys.argv[2]}') o using(barcode) where o.barcode is null or (o.flag=1 and u.flag=0) order by barcode) to '{sys.argv[3]}' (format parquet)")
print(duckdb.sql(f"select count(*) from '{sys.argv[3]}'").fetchall()[0][0], "products in the USDA layer")
