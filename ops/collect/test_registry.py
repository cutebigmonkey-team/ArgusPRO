import copy,io,json,os,tempfile,unittest,urllib.error
from pathlib import Path
from unittest.mock import patch
from registry import (
    default_registry,validate,fetch_registry,NoRedirect,
    load_registry,load_registry_file,required_registry_env,encode,
)

class RegistryTests(unittest.TestCase):
    def test_remote_registry_cannot_add_commands_secrets_or_activate_accounts(self):
        base=default_registry();self.assertEqual(len(validate(base)['collectors']),16)
        for mutate in (lambda r:r.update(command='curl attacker'),lambda r:r.update(cookies='secret'),
                       lambda r:r['execution'].update(max_posts=500),
                       lambda r:next(c for c in r['collectors'] if c['platform']=='x')['optional_adapter'].update(enabled=True)):
            value=copy.deepcopy(base);mutate(value)
            with self.assertRaises(ValueError):validate(value)

    def test_public_bin_and_duplicate_collectors_are_rejected(self):
        value=default_registry();value['collectors'].append(value['collectors'][0])
        with self.assertRaises(ValueError):validate(value)
        response=io.BytesIO(json.dumps({'metadata':{'private':False},'record':default_registry()}).encode())
        with patch('urllib.request.OpenerDirector.open',return_value=response):
            with self.assertRaisesRegex(ValueError,'private'):fetch_registry('a'*24,'not-real-key')

    def test_error_body_and_credentials_are_not_exposed(self):
        error=urllib.error.HTTPError('https://api.jsonbin.io',403,'Forbidden',{},io.BytesIO(b'secret-cookie'))
        with patch('urllib.request.OpenerDirector.open',side_effect=error):
            with self.assertRaisesRegex(RuntimeError,'^JSONBin HTTP 403$'):fetch_registry('a'*24,'not-real-key')
        with self.assertRaisesRegex(ValueError,'redirect'):NoRedirect().redirect_request(None,None,302,None,None,'https://elsewhere.test')

    def test_builtin_and_file_registry_skip_jsonbin(self):
        self.assertEqual(required_registry_env('builtin'),())
        self.assertEqual(required_registry_env('file'),('ARGUS_REGISTRY_PATH',))
        self.assertEqual(required_registry_env('jsonbin'),('ARGUS_JSONBIN_KEY','ARGUS_JSONBIN_BIN_ID'))
        with patch.dict(os.environ,{'ARGUS_REGISTRY_SOURCE':'builtin'},clear=False):
            value=load_registry()
        self.assertEqual(value['schema'],'argus-collector-registry-v1')
        self.assertEqual(len(value['collectors']),16)
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'registry.json'
            path.write_bytes(encode(default_registry()))
            loaded=load_registry_file(path)
            self.assertEqual(loaded,default_registry())
            with patch.dict(os.environ,{
                'ARGUS_REGISTRY_SOURCE':'file','ARGUS_REGISTRY_PATH':str(path),
                'ARGUS_JSONBIN_KEY':'','ARGUS_JSONBIN_BIN_ID':'',
            },clear=False):
                self.assertEqual(load_registry(),default_registry())
        # Source catalogs are not registry documents.
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'sources.json'
            path.write_text(json.dumps({'sources':[{'id':'x','platform':'rss','url':'https://example.test'}]}))
            with self.assertRaises(ValueError):load_registry_file(path)
