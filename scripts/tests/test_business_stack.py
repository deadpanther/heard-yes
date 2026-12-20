import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location('business_stack', Path(__file__).parents[1] / 'business_stack.py')
stack = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = stack
spec.loader.exec_module(stack)


class BusinessStackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = self.root / 'businesses.json'
        self.data = {'businesses': [
            {'id': 'clinic', 'domain': 'clinic.example.com', 'profile': 'clinic',
             'timezone': 'UTC', 'backend_env': 'secret-clinic.env'},
            {'id': 'salon', 'domain': 'salon.example.com', 'profile': 'salon',
             'timezone': 'America/Los_Angeles', 'backend_env': 'secret-salon.env'}]}

    def load(self):
        self.manifest.write_text(json.dumps(self.data))
        return stack.load_manifest(self.manifest)

    def test_isolated_backends_networks_storage_frontend_profiles_and_exact_hosts(self):
        businesses = self.load()  # does not read or require any private environment file
        config, caddy, example = stack.generate(businesses, self.root)
        a, b = config['services']['backend-clinic'], config['services']['backend-salon']
        self.assertFalse(set(a['networks']) & set(b['networks']))
        self.assertFalse(set(a['volumes']) & set(b['volumes']))
        self.assertEqual(a['environment']['CLINIC_ID'], 'clinic')
        self.assertEqual(b['environment']['DATABASE_URL'], '')
        self.assertEqual(config['services']['frontend-salon']['build']['args']['NEXT_PUBLIC_BUSINESS_PROFILE'], 'salon')
        self.assertEqual(config['services']['frontend-clinic']['environment']['BACKEND_URL'], 'http://backend-clinic:8000')
        self.assertEqual(set(name for name, service in config['services'].items() if service.get('ports')), {'gateway'})
        self.assertEqual(caddy.count('log default'), 1)
        self.assertIn('clinic.example.com {', caddy)
        self.assertIn('salon.example.com {', caddy)
        self.assertIn('env.SALON_APP_PASSWORD_HASH', caddy)
        self.assertIn('header_up -Authorization', caddy)
        self.assertNotIn('{$APP_DOMAIN}', caddy)
        self.assertNotIn('frontend:3000', caddy)
        self.assertIn('CLINIC_APP_USERNAME=', example)

    def test_postgres_url_is_explicit_per_business(self):
        self.data['businesses'][1]['storage'] = 'postgres'
        config, _, example = stack.generate(self.load(), self.root)
        self.assertEqual(config['services']['backend-salon']['environment']['DATABASE_URL'],
                         '${SALON_DATABASE_URL:?Set SALON_DATABASE_URL}')
        self.assertIn('SALON_DATABASE_URL=', example)
        self.assertNotIn('CLINIC_DATABASE_URL=', example)

    def test_hospitality_and_education_profiles_are_routed_to_their_own_services(self):
        self.data['businesses'] = [dict(id=p, domain=p+'.example.com', profile=p,
            timezone='UTC', backend_env=p+'.env') for p in ['restaurant','bar','school','university']]
        config, caddy, _ = stack.generate(self.load(), self.root)
        for profile in ['restaurant','bar','school','university']:
            self.assertEqual(config['services']['backend-'+profile]['environment']['BUSINESS_PROFILE'], profile)
            self.assertEqual(config['services']['frontend-'+profile]['build']['args']['NEXT_PUBLIC_BUSINESS_PROFILE'], profile)
            self.assertIn(profile+'.example.com {', caddy)

    def test_ambiguous_or_injected_manifest_is_rejected(self):
        original = copy.deepcopy(self.data)
        for key, value in [('id', 'clinic'), ('domain', 'clinic.example.com'), ('backend_env', 'secret-clinic.env'),
                           ('domain', '*.example.com'), ('domain', 'example.com { respond stolen }'),
                           ('domain', 'a..example.com'), ('domain', 'https://salon.example.com'),
                           ('id', 'clinic_2'), ('profile', 'arbitrary'), ('timezone', 'Not/AZone'),
                           ('storage', 'redis'), ('backend_env', '${PRIVATE_FILE}'), ('unexpected', 'value')]:
            with self.subTest(key=key, value=value):
                self.data = copy.deepcopy(original)
                self.data['businesses'][1][key] = value
                with self.assertRaises(ValueError):
                    self.load()

    def test_no_output_directory_is_overwritten(self):
        from unittest.mock import patch
        self.load()
        output = self.root / 'output'
        with patch.object(sys, 'argv', ['business_stack', str(self.manifest), '--output', str(output)]):
            self.assertEqual(stack.main(), 0)
            (output / 'Caddyfile').write_text('operator edits')
            self.assertEqual(stack.main(), 1)
        self.assertEqual((output / 'Caddyfile').read_text(), 'operator edits')


if __name__ == '__main__':
    unittest.main()
