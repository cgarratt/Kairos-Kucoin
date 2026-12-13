import json
import tempfile
import unittest
from unittest.mock import patch
import history_data as h

class Relative(unittest.TestCase):
    def test_pairs_cache_and_denials(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(h.market,'STATE_PATH',tmp+'/t.db'), patch.object(h.urllib.request,'urlopen') as get:
            response = get.return_value.__enter__.return_value
            response.read.return_value = json.dumps(dict(code=200000,data=[['86400','1','2','2','1','3','4']])).encode()
            for s in sorted(h.BTC_HISTORY)+['ETHUSDT']:
                r=h.ohlcv(s,limit=1,now=172800)
                self.assertEqual(r['status'],'OK')
                self.assertFalse(r['cache_hit'])
                self.assertIn(s.replace('BTC','-BTC').replace('USDT','-USDT'),get.call_args.args[0].full_url)
                self.assertTrue(h.ohlcv(s,limit=1,now=172800)['cache_hit'])
            get.reset_mock()
            for s in ['PLUMEBTC','VIRTUALBTC','BTCBTC','HYPEBTC','ETH-BTC']:
                self.assertEqual(h.ohlcv(s)['status'],'DATA_ERROR')
            get.assert_not_called()

    def test_api_failure(self):
        with patch.object(h.market,'cooldown',return_value=0), patch.object(h.urllib.request,'urlopen') as get:
            get.return_value.__enter__.return_value.read.return_value=b'{"code":"400100","msg":"token=private"}'
            r=h._fetch('SOLBTC',0,86400)
            self.assertEqual((r['provider_code'],r['provider_message'],r['records']),('400100','[redacted]',[]))
