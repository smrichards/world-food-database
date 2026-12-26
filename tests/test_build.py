"""python3 -m unittest tests/test_build.py (needs duckdb, numpy, pyarrow). Made-up products, only to find bugs."""
import gzip, json, os, subprocess, sys, tempfile, unittest
import duckdb
HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "build")
COLS = """code product_name generic_name quantity brands brand_owner owner countries_tags categories_tags serving_size no_nutrition_data
data_quality_errors_tags image_nutrition_url energy-kcal_100g energy-kj_100g energy_100g proteins_100g carbohydrates_100g carbohydrates-total_100g
fat_100g saturated-fat_100g sugars_100g fiber_100g salt_100g sodium_100g polyols_100g erythritol_100g alcohol_100g serving_quantity
unique_scans_n last_modified_t last_updated_t""".split()
def run(*args): return subprocess.run([sys.executable, *args], cwd=HERE, capture_output=True, text=True)
def row(code, kcal, p, c, f, **more):
    v = {"code": code, "product_name": 'A "quoted" name', "energy-kcal_100g": kcal, "proteins_100g": p, "carbohydrates_100g": c, "fat_100g": f, "last_modified_t": 1760000000}
    v.update({k.replace("__", "-"): x for k, x in more.items()}); return "\t".join(str(v.get(k, "")) for k in COLS)
class WorldFood(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = tempfile.TemporaryDirectory(); d = cls.t.name
        rows = [row("0012345678905", 400, 10, 60, 13.3, sugars_100g=5), row("96385074", 42, 0, 10.6, 0, quantity="330 ml"),
                row("4006381333931", 1674, 10, 60, 13.3), row("4006381333932", 400, 10, 60, 13.3), row("5901234123457", 400, 90, 60, 13),
                row("0036000291452", "", 10, 60, 13), row("8712345678906", 800, 2, 10, 2), row("4902102072618", "", 5, 10, 2), row("5000159407236", 200, 10, 10, 13.3), row("012345678905", 90, 1, 1, 1),
                row("4000417025005", 400, 10, 60, 13.3), row("7613035334403", 400, 10, 60, 13.3)]
        with gzip.open(d + "/off.csv.gz", "wt") as f: f.write("\t".join(COLS) + "\n" + "\n".join(rows) + "\n")
        duckdb.sql(f"copy (select '4902102072618' barcode, 78.0 kcal, 5.0 protein, 10.0 carbs, 2.0 fat, 'g' basis, 'ocr_json' as method, 0.98 confidence) to '{d}/r.parquet'")
        duckdb.sql(f"copy (select '5000159407236' barcode, 400.0 kcal, 20.0 protein, 20.0 carbs, 26.7 fat, 'g' basis, 0.98 confidence, '100g' evidence, false prepared, epoch(date '2026-06-01')::bigint photo_uploaded union all select '4000417025005', 300, 12, 50, 6, 'g', 0.98, '100g', false, epoch(date '2019-06-01')::bigint union all select '7613035334403', 400, 0, 60, 13.3, 'g', 0.98, '100g', false, epoch(date '2026-06-01')::bigint) to '{d}/ph.parquet'")
        for args in (["extract_off.py", d+"/off.csv.gz", d+"/off.parquet"], ["clean.py", d+"/off.parquet", d+"/p.parquet", "--recovered", d+"/r.parquet", "--photos", d+"/ph.parquet"], ["pack.py", d+"/p.parquet", d+"/w.bwf"]):
            r = run(*args); assert r.returncode == 0, r.stderr
        cls.p = {x["barcode"]: x for x in duckdb.sql(f"select * from '{d}/p.parquet'").to_arrow_table().to_pylist()}
    @classmethod
    def tearDownClass(cls): cls.t.cleanup()
    def test_codes(self):
        self.assertIn(12345678905, self.p); self.assertIn(96385074, self.p)
        self.assertNotIn(4006381333932, self.p, "wrong check digit"); self.assertNotIn(5901234123457, self.p, "more nutrients than food")
        self.assertNotIn(36000291452, self.p, "missing energy is never guessed")
    def test_duplicate_code_keeps_the_consistent_record(self): self.assertEqual(self.p[12345678905]["kcal"], 400)
    def test_missing_is_not_zero(self): self.assertIsNone(self.p[12345678905]["fiber"]); self.assertEqual(self.p[12345678905]["sugars"], 5)
    def test_kilojoules_typed_as_calories(self): self.assertAlmostEqual(self.p[4006381333931]["kcal"], 400, delta=1); self.assertTrue(self.p[4006381333931]["fixed_energy"])
    def test_disagreeing_energy_is_flagged(self): self.assertTrue(self.p[8712345678906]["w_energy"])
    def test_recovered_record_is_kept(self): self.assertEqual((self.p[4902102072618]["kcal"], self.p[4902102072618]["source"]), (78, "off-ocr_json"))
    def test_wrong_serving_values_are_replaced_from_the_label_photo(self): self.assertEqual((self.p[5000159407236]["kcal"], self.p[5000159407236]["protein"], self.p[5000159407236]["source"]), (400, 20, "off-ocr_json"))
    def test_an_old_photo_only_warns_about_a_sound_record(self): self.assertEqual((self.p[4000417025005]["kcal"], self.p[4000417025005]["photo"], self.p[4000417025005]["w_photo"]), (400, "older photo", True))
    def test_a_row_the_reader_lost_does_not_erase_a_nutrient(self): self.assertEqual((self.p[7613035334403]["protein"], self.p[7613035334403]["photo"]), (10, "photo misread"))
    def test_volume_basis(self): self.assertEqual(self.p[96385074]["basis"], "ml")
    def test_pack_reads_back(self): r = run("verify.py", self.t.name+"/w.bwf", self.t.name+"/p.parquet"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
    def test_release_refuses_a_collapse(self):
        d = self.t.name; open(d+"/m.json", "w").write(json.dumps({"base": {"sha256": "x"}})); duckdb.sql(f"copy (select * from '{d}/p.parquet' limit 1) to '{d}/few.parquet' (format parquet)")
        r = run("release.py", d+"/few.parquet", d+"/rel", "--url", "https://example.invalid/", "--base", d+"/p.parquet", "--base-manifest", d+"/m.json")
        self.assertNotEqual(r.returncode, 0); self.assertIn("Refused", r.stderr)
    def test_full_release_then_delta(self):
        d = self.t.name; url = "https://example.invalid/"; b = f"{d}/p.parquet"
        r = run("release.py", b, d+"/full", "--url", url, "--date", "2026-01-01"); self.assertEqual(r.returncode, 0, r.stderr)
        duckdb.sql(f"copy (select * replace(case when barcode=96385074 then 50.0 else kcal end as kcal) from '{b}' where barcode<>4006381333931) to '{d}/next.parquet' (format parquet)")
        r = run("release.py", d+"/next.parquet", d+"/delta", "--url", url, "--date", "2026-01-08", "--base", b, "--base-manifest", d+"/full/manifest.json", "--force")
        self.assertEqual(r.returncode, 0, r.stderr); m = json.loads(open(d+"/delta/manifest.json").read())
        self.assertEqual((m["base"]["date"], m["delta"]["products"], m["delta"]["removed"], m["delta"]["baseSHA256"]), ("2026-01-01", 1, 1, m["base"]["sha256"]))
if __name__ == "__main__": unittest.main()
