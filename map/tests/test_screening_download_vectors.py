"""Check analytical ingestion fails closed on incomplete publisher responses."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("screening_download_vectors", PROJECT / "tools/screening/download_vectors.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class VectorIngestionChecks(unittest.TestCase):
    def test_complete_ids_allow_source_order_and_integral_float(self):
        features = [{"properties": {"OBJECTID": 2.0}}, {"properties": {"OBJECTID": 1}}]
        module.verify_feature_ids(features, [1, 2], "OBJECTID")

    def test_missing_and_unexpected_ids_fail(self):
        with self.assertRaises(ValueError):
            module.verify_feature_ids([{"properties": {"OBJECTID": 1}}], [1, 2], "OBJECTID")
        with self.assertRaises(ValueError):
            module.verify_feature_ids([{"properties": {"OBJECTID": 3}}], [1], "OBJECTID")

    def test_duplicate_ids_fail(self):
        with self.assertRaises(ValueError):
            module.verify_feature_ids([{"id": 1}, {"id": 1}], [1, 2], "OBJECTID")

    def test_zero_matches_are_valid(self):
        module.verify_feature_ids([], [], "OBJECTID")

    def test_raw_geometry_defects_are_counted(self):
        polygon = {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]]}
        result = module.geometry_summary([{"geometry": polygon}, {"geometry": None}])
        self.assertEqual(result["invalid_geometry_count"], 1)
        self.assertEqual(result["null_geometry_count"], 1)

    def test_modified_cached_payload_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="rez-ingestion-test-") as scratch:
            project = Path(scratch)
            folder = project / "raw/test"
            folder.mkdir(parents=True)
            payload = folder / "test.geojson"
            payload.write_text('{"type":"FeatureCollection","features":[]}')
            record = {"status": "ok", "geojson": "raw/test/test.geojson", "sha256": module.digest(payload)}
            (folder / "record.json").write_text(json.dumps(record))
            with patch.object(module, "PROJECT", project), patch.object(module, "RAW", project / "raw"):
                self.assertEqual(module.cached_record({"id": "test"}), record)
                payload.write_text("corrupted")
                self.assertIsNone(module.cached_record({"id": "test"}))

    def test_acquisition_preserves_unreferenced_raw_pages(self):
        """Earlier raw attempts are source inputs, never automatic cleanup targets."""
        with tempfile.TemporaryDirectory(prefix="rez-raw-preservation-") as scratch:
            project = Path(scratch)
            raw = project / "raw"
            folder = raw / "test"
            page = folder / "pages/earlier_attempt.geojson"
            page.parent.mkdir(parents=True)
            content = b'{"type":"FeatureCollection","features":[]}'
            page.write_bytes(content)
            metadata = {"fields": [{"name": "OBJECTID", "type": "esriFieldTypeOID"}],
                        "geometryType": "esriGeometryPolygon"}

            def fake_request(url, params, output, **kwargs):
                if params.get("returnCountOnly"):
                    result = {"count": 0}
                elif params.get("returnIdsOnly"):
                    result = {"objectIds": []}
                else:
                    result = metadata
                module.atomic_json(output, result)
                return result

            layer = {"id": "test", "title": "Test", "endpoint": "https://example.invalid/public",
                     "source": "https://example.invalid/catalogue", "license": "Test public licence", "publisher": "Test"}
            with patch.object(module, "PROJECT", project), patch.object(module, "RAW", raw), patch.object(module, "request_json", fake_request):
                name, record = module.fetch_arcgis(layer)
            self.assertEqual(record["feature_count"], 0)
            self.assertEqual(page.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
