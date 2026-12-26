# World food database

Nutrition for about 3.5 million packaged foods by barcode, in files small enough to keep on a phone and search with no network.

**The first release is not out yet.** Downloads will be under [Releases](../../releases): `manifest.json` in the `current` release will name the newest files, with their sizes and SHA-256.

| File | From | Licence |
|---|---|---|
| `world-DATE.bwf` | [Open Food Facts](https://world.openfoodfacts.org) | [ODbL 1.0](LICENSE-ODbL-1.0.txt) |
| `world-DATE-delta.bwf` | What changed since the full file, in some releases | ODbL 1.0 |
| `usda-DATE.bwf` | [USDA FoodData Central](https://fdc.nal.usda.gov) branded foods, only barcodes the first file lacks or has doubts about | [CC0 1.0](LICENSE-CC0-1.0.txt) |

The Open Food Facts and USDA files are separate databases and are never merged.

## Credit

Contains information from Open Food Facts, © Open Food Facts contributors, which is made available under the
[Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/1-0/). Individual contents are under the
[Database Contents License](https://opendatacommons.org/licenses/dbcl/1-0/). If you publish a database made from it, share it on the same terms.

## What was changed

Barcodes with a wrong check digit are left out, and one record is kept per barcode. Impossible records are refused. Calories are corrected when the
cause is clear, such as kilojoules typed as kilocalories. About 73,000 products have values read from their own label photo on Open Food Facts, either
because the record had none or because the newest clear photo disagreed. Records that still look doubtful carry a warning flag. A missing nutrient stays
missing; it is never written as zero. Everything read from photos is in `data/`, under the ODbL too.

The data is crowd-entered. In a check of 137 records against photographs of their labels, 81.8% matched on calories, protein, carbohydrate and fat
together. **Check the package when it matters, especially for allergies or a medical diet.** This is not medical advice, and there is no warranty.

## Building it

`build/run.sh` does everything the weekly job (`.github/workflows/release.yml`) does, and `python3 -m unittest tests/test_build.py` checks the rules
on made-up products.

## File format (`world-food-pack-v1`)

Little endian. Values are per 100 g, or per 100 ml when flag 1 is set.

```
"BWF1" | u32 metaLength | meta JSON | u32 blockCount | blockCount x (u64 firstBarcode, u64 offset) | blocks
```

A block is raw DEFLATE (RFC 1951) and ends where the next begins. Barcodes are plain integers, so leading zeros do not matter. Inside a block:

```
u32 n | u32 length of varints | n varints: gap from the previous barcode
9 columns of n u16 (all low bytes, then all high bytes), 0xFFFF = not on the label:
  kcal, protein, carbohydrate, fat, saturated fat, sugars, fibre (each x10), sodium (mg), serving (x10 g or ml)
n u8 flags | n u8 source | n u16 day last changed (days since 2010-01-01, low bytes then high)
names, brands, serving texts: UTF-8, each ending in "\n"
```

Flags: 1 per 100 ml · 2 energy disagrees with the other numbers · 4 a part exceeds its whole · 8 all zeros · 16 a shop's own code · 32 energy
corrected · 64 worked out, or read from a label photo · 128 unusual for its kind, perhaps one serving. A delta's meta JSON also has `baseSHA256` and `removed`, the barcodes to drop.
