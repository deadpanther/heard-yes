import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('check_docs', Path(__file__).parents[1] / 'check_docs.py')
docs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(docs)


class DocumentationChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'docs').mkdir()
        (self.root / 'docs/guide.md').write_text('# Guide\n\n## A heading\n')
        self.navigation('guide.md')
        self.regenerate()

    def navigation(self, path):
        (self.root / 'docs/navigation.json').write_text(json.dumps({'sections': [
            {'title': 'Guides', 'description': 'Supported guides.', 'entries': [{'path': path}]}]}))

    def regenerate(self):
        (self.root / 'docs/index.md').write_text(docs.render_index(self.root))

    def test_guide_and_heading_links_pass_without_external_requests(self):
        (self.root / 'README.md').write_text('[Guide](docs/guide.md#a-heading)\n[External](https://never-contact.invalid)')
        self.assertEqual(docs.check(self.root), [])

    def test_missing_file_and_anchor_fail_with_source_locations(self):
        (self.root / 'README.md').write_text('[Missing](docs/missing.md)\n[Anchor](docs/guide.md#wrong)')
        problems = docs.check(self.root)
        self.assertTrue(any('README.md' in item and 'missing.md' in item for item in problems))
        self.assertTrue(any('README.md' in item and '#wrong' in item for item in problems))

    def test_unlisted_public_guide_fails_until_navigation_is_updated(self):
        (self.root / 'docs/new-guide.md').write_text('# New guide\n')
        self.assertTrue(any('new-guide.md' in item for item in docs.check(self.root)))

    def test_stale_index_fails_and_regeneration_is_idempotent(self):
        (self.root / 'docs/guide.md').write_text('# Changed title\n')
        self.assertTrue(any('Regenerate' in item for item in docs.check(self.root)))
        self.regenerate()
        before = (self.root / 'docs/index.md').read_bytes()
        self.regenerate()
        self.assertEqual((self.root / 'docs/index.md').read_bytes(), before)
        self.assertEqual(docs.check(self.root), [])

    def test_example_links_inside_fenced_code_are_ignored(self):
        (self.root / 'README.md').write_text('```md\n[Example](not-a-real-file.md)\n```\n')
        self.assertEqual(docs.check(self.root), [])

    def test_navigation_cannot_read_outside_the_repository(self):
        self.navigation('../../outside.md')
        with self.assertRaisesRegex(ValueError, 'leaves the repository'):
            docs.render_index(self.root)
