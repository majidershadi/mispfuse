import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('inventory', Path(__file__).resolve().parents[1] / 'tools/misp42_inventory.py')
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)


class MigrationTests(unittest.TestCase):
    def test_inventory_detects_workflows_without_secrets_or_source_changes(self):
        text = '[hunt]\nsearch = | mispsearch field=dest prefix=x misp_http_body=SECRET | outputlookup intel.csv\nis_scheduled = 1\n[contribute]\naction.misp_alert_create_event = 1\n[unrelated]\nsearch = index=main\n'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'savedsearches.conf'
            path.write_text(text)
            report = inventory.inventory(path)
            self.assertEqual(path.read_text(), text)
        self.assertEqual(len(report['items']), 2)
        self.assertEqual(report['items'][0]['workflows'], ['enrichment'])
        self.assertTrue(report['items'][0]['scheduled'])
        self.assertNotIn('SECRET', str(report))
        self.assertTrue(report['items'][0]['review_required'])


if __name__ == '__main__':
    unittest.main()
