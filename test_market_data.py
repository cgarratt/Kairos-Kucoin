import copy,io,json,tempfile,time,unittest,urllib.error
from unittest.mock import patch,MagicMock
import market_data as m

class QuotesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old=m.STATE_PATH;m.STATE_PATH=self.tmp.name+'/guard.db';m._CACHE=None
        m._LAST_UPSTREAM=None
        self.payload={'code':'200000','data':{'time':int(time.time()*1000),'ticker':[{'symbol':s[:-4]+'-USDT','last':'100','buy':'99','sell':'101'} for s in m.SYMBOLS]}}
    def tearDown(self):m.STATE_PATH=self.old;m._CACHE=None;m._LAST_UPSTREAM=None;self.tmp.cleanup()
    def response(self,payload=None):
        response=MagicMock();response.__enter__.return_value=response;response.read.return_value=json.dumps(payload or self.payload).encode();response.headers={};response.status=200;return response
    def test_single_request_all_tokens_and_cache_timestamp_preserved(self):
        with patch.object(m.urllib.request,'urlopen',return_value=self.response()) as net:
            a=m.spot_prices();a['records'].clear();b=m.spot_prices(['BTCUSDT'])
            self.assertEqual(len(b['records']),1);self.assertEqual(b['as_observed_utc'],m.utc(self.payload['data']['time']/1000));net.assert_called_once()
    def test_missing_pair_rejects_complete_valuation(self):
        self.payload['data']['ticker'].pop()
        with self.assertRaises(ValueError):m.validate(self.payload)
    def test_stale_and_future_times_rejected(self):
        for seconds in (-181,31):
            self.payload['data']['time']=(time.time()+seconds)*1000
            with self.assertRaises(ValueError):m.validate(self.payload)
    def test_nonfinite_zero_negative_and_crossed_rejected(self):
        for value in ('NaN','Infinity','0','-1'):
            p=copy.deepcopy(self.payload);p['data']['ticker'][0]['last']=value
            with self.assertRaises(ValueError):m.validate(p)
        self.payload['data']['ticker'][0]['buy']='102'
        with self.assertRaises(ValueError):m.validate(self.payload)
    def test_duplicate_rejected(self):
        self.payload['data']['ticker'].append(self.payload['data']['ticker'][0])
        with self.assertRaises(ValueError):m.validate(self.payload)
    def test_rate_pause_persists_without_new_network(self):
        exc=urllib.error.HTTPError(m.URL,429,'rate',{'Retry-After':'120'},None)
        with patch.object(m.urllib.request,'urlopen',side_effect=exc) as net:
            a=m.spot_prices();b=m.spot_prices()
            self.assertEqual(a['http_status'],429);self.assertEqual(b['records'],[]);net.assert_called_once()
    def test_http200_api_rate_limit_is_not_cached_as_prices(self):
        with patch.object(m.urllib.request,'urlopen',return_value=self.response({'code':'429000'})) as net:
            self.assertEqual(m.spot_prices()['http_status'],429);m.spot_prices();net.assert_called_once()
    def test_timeout_and_malformed_json_fail_closed(self):
        for error in (TimeoutError(),ValueError('bad json')):
            with patch.object(m.urllib.request,'urlopen',side_effect=error) as net:
                self.assertEqual(m.spot_prices()['status'],'DATA_ERROR');self.assertIsNone(m._CACHE);net.assert_called_once()
    def test_invalid_symbols_no_request(self):
        with patch.object(m.urllib.request,'urlopen') as net:
            self.assertEqual(m.spot_prices(['BTC-USDT'])['status'],'DATA_ERROR');net.assert_not_called()
    def test_api_rejection_keeps_original_http_code_and_safe_message(self):
        payload={'code':'400100','msg':'Invalid request parameters','ignored':'DO_NOT_LOG'}
        with patch.object(m.urllib.request,'urlopen',return_value=self.response(payload)):
            with self.assertLogs(m.__name__,'WARNING') as logs:
                result=m.spot_prices()
        self.assertEqual(result['http_status'],200)
        self.assertEqual(result['provider_code'],'400100')
        self.assertEqual(result['provider_message'],'Invalid request parameters')
        self.assertEqual(result['error_category'],'PROVIDER_REJECTION')
        self.assertIn('observed_at_utc',result)
        self.assertNotIn('DO_NOT_LOG',str(logs.output))
        self.assertIsNone(m._CACHE)

    def test_http_access_denied_reads_bounded_error_and_sanitizes(self):
        body=io.BytesIO(b'{"code":"400006","msg":"api-key=do-not-log"}')
        exc=urllib.error.HTTPError(m.URL,403,'denied',{},body)
        with patch.object(m.urllib.request,'urlopen',side_effect=exc), self.assertLogs(m.__name__,'WARNING') as logs:
            result=m.spot_prices()
        self.assertEqual(result['http_status'],403)
        self.assertEqual(result['provider_code'],'400006')
        self.assertEqual(result['error_category'],'ACCESS_DENIED')
        self.assertEqual(result['provider_message'],'[redacted]')
        self.assertNotIn('do-not-log',str(logs.output))

    def test_explicit_region_restriction_is_distinct_from_generic_403(self):
        self.assertEqual(m.upstream_category(403,{'msg':'Unavailable in your jurisdiction'}),'REGIONAL_RESTRICTION')
        self.assertEqual(m.upstream_category(403,None),'ACCESS_DENIED')
        self.assertEqual(m.upstream_category(503,None),'UPSTREAM_UNAVAILABLE')
        self.assertEqual(m.upstream_category(200,{'code':'500000'}),'UPSTREAM_UNAVAILABLE')

    def test_numeric_success_still_requires_all_valid_pairs(self):
        self.payload['code']=200000
        self.assertEqual(len(m.validate(self.payload)['records']),12)
        self.payload['code']=200000.0
        with self.assertRaises(ValueError):m.validate(self.payload)

    def test_json_rate_limit_preserves_wire_status(self):
        payload={'code':'429000','msg':'Too many requests'}
        with patch.object(m.urllib.request,'urlopen',return_value=self.response(payload)) as net:
            result=m.spot_prices()
            self.assertEqual((result['http_status'],result['upstream_http_status']),(429,200))
            self.assertEqual(result['provider_code'],'429000')
            self.assertEqual(result['error_category'],'RATE_LIMIT')
            self.assertGreater(result['retry_after_seconds'],0)
            m.spot_prices()
            net.assert_called_once()

    def test_passive_health_and_stale_cache_are_independent(self):
        with patch.object(m.urllib.request,'urlopen',return_value=self.response()) as net:
            self.assertEqual(m.spot_health()['status'],'NOT_CHECKED')
            net.assert_not_called()
            m.spot_prices()
            self.assertEqual(m.spot_health()['status'],'OK')
            net.assert_called_once()
            with patch.object(m.time,'time',return_value=time.time()+181):
                self.assertEqual(m.spot_health()['status'],'STALE')
                self.assertEqual(m.spot_prices()['error_category'],'INVALID_DATA')
            self.assertEqual(net.call_count,2)

    def test_reset_header_milliseconds(self):
        self.assertEqual(m.retry_deadline({'gw-ratelimit-reset':'30000'},100),130)

if __name__=='__main__':unittest.main()
