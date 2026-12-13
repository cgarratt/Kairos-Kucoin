"""Check remote discovery and optionally probe the ten active Spot pairs."""
import argparse
import asyncio
import json
from datetime import datetime, timezone
from math import isfinite
from urllib.parse import urlsplit
from fastmcp import Client
from server import EXPECTED_TOOLS
from market_data import provider_details

ACTIVE = tuple(symbol + "USDT" for symbol in ("BTC", "ETH", "SOL", "LINK", "HYPE", "HBAR", "SUI", "ONDO", "PUMP", "PEPE"))

async def verify(url, expected_version, probe_spot):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Use HTTPS /mcp sin credenciales ni parámetros')
    async with Client(url,timeout=30) as client:
        names=sorted(t.name for t in await client.list_tools())
        info=await client.call_tool('get_kairos_kucoin_service_info',{})
        body=json.loads(info.content[0].text)
        ok=set(names)==set(EXPECTED_TOOLS) and body.get('version')==expected_version
        report = {'tools': names, 'service_info': body, 'discovery_ok': ok}
        if ok and probe_spot:
            result = await client.call_tool('get_kairos_kucoin_spot_prices', {'symbols': list(ACTIVE)})
            quote = json.loads(result.content[0].text)
            records = quote.get('records', [])
            ok = (quote.get('status') == 'OK' and quote.get('source') == 'KuCoin Spot'
                  and len(records) == len(ACTIVE) and {r['symbol'] for r in records} == set(ACTIVE))
            if ok:
                try:
                    stamp = datetime.fromisoformat(quote['as_observed_utc'].replace('Z', '+00:00'))
                    age = (datetime.now(timezone.utc) - stamp).total_seconds()
                    ok = -30 <= age <= 180 and all(
                        r['source'] == 'KuCoin Spot'
                        and r['as_observed_utc'] == quote['as_observed_utc']
                        and all(isfinite(float(r[k])) and float(r[k]) > 0 for k in ('price','best_bid','best_ask'))
                        and float(r['best_bid']) <= float(r['best_ask']) for r in records)
                except (KeyError, TypeError, ValueError, OverflowError):
                    ok = False
            code, message = provider_details({'code': quote.get('provider_code'),
                                               'msg': quote.get('provider_message')})
            report['spot'] = {'status': quote.get('status'), 'source': quote.get('source'),
                              'as_observed_utc': quote.get('as_observed_utc'),
                              'pairs': sorted(r['symbol'] for r in records),
                              'http_status': quote.get('http_status'),
                              'upstream_http_status': quote.get('upstream_http_status'),
                              'provider_code': code, 'provider_message': message,
                              'error_category': quote.get('error_category')}
        report['status'] = 'OK' if ok else 'FAIL'
        print(json.dumps(report, indent=2))
        return 0 if ok else 2

if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Verifica cuatro herramientas publicadas y versión remota')
    parser.add_argument('url',help='Endpoint HTTPS del servicio existente, terminado en /mcp')
    parser.add_argument('--expected-version', default='1.1.2')
    parser.add_argument('--spot', action='store_true', help='Realiza una consulta Spot de solo lectura')
    args=parser.parse_args()
    raise SystemExit(asyncio.run(verify(args.url, args.expected_version, args.spot)))
