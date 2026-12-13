"""Public KuCoin Spot quotes (history is implemented separately). No account keys, orders, or background jobs."""
import copy
import datetime as dt
import email.utils
import json
import math
import logging
import re
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request

SYMBOLS=tuple(s+'USDT' for s in ('BTC','ETH','SOL','LINK','HYPE','HBAR','SUI','ONDO','PUMP','PLUME','PEPE','VIRTUAL'))
URL='https://api.kucoin.com/api/v1/market/allTickers'
STATE_PATH=os.getenv('KUCOIN_GUARD_DB','/tmp/kairos-kucoin-guard.sqlite3')
_LOCK=threading.Lock()
_CACHE=None
_LAST_UPSTREAM=None
_LOG = logging.getLogger(__name__)

def utc(stamp):return dt.datetime.fromtimestamp(stamp,dt.timezone.utc).isoformat()

def cooldown(until=None):
    with sqlite3.connect(STATE_PATH,timeout=2) as db:
        db.execute('CREATE TABLE IF NOT EXISTS cooldown (id INTEGER PRIMARY KEY, until REAL)')
        if until is not None:db.execute('INSERT INTO cooldown VALUES(1,?) ON CONFLICT(id) DO UPDATE SET until=max(until,excluded.until)',(until,))
        row=db.execute('SELECT until FROM cooldown WHERE id=1').fetchone()
        return row[0] if row else 0

def retry_deadline(headers,now):
    headers=headers or {}
    values=[now+1]
    raw=headers.get('Retry-After')
    if raw:
        try:values.append(now+float(raw))
        except ValueError:
            try:values.append(email.utils.parsedate_to_datetime(raw).timestamp())
            except (ValueError,TypeError,OverflowError):pass
    try:
        reset=float(headers.get('gw-ratelimit-reset','nan'))
        if math.isfinite(reset) and reset>=0:values.append(now+reset/1000)
    except ValueError:pass
    return max(values) if len(values)>1 else now+60

def failure(reason,**meta):
    return dict(status='DATA_ERROR',source='KuCoin Spot',provider='KUCOIN',reason=reason,records=[],**meta)

def blocked(until, **meta):
    return failure('KuCoin rate limit; requests paused', http_status=429,
                   retry_at_utc=utc(until),
                   retry_after_seconds=max(0, math.ceil(until-time.time())), **meta)


def provider_details(payload):
    if not isinstance(payload, dict):
        return None, None
    code = payload.get('code')
    code = str(code) if type(code) in (str, int) and re.fullmatch(r'[0-9]{1,12}', str(code)) else None
    message = next((payload[key] for key in ('msg', 'message')
                    if isinstance(payload.get(key), str) and payload[key].strip()), None)
    if message is None:
        return code, None
    # Keep short diagnostic prose only. Suppress payloads likely to contain secrets or addresses.
    message = ' '.join(message.split())
    if (re.search(r'https?://|[=@{}<>]|[\w-]{24,}|\b(?:bearer|authorization|cookie|secret|token|api[-_ ]?key|passphrase|password)\b', message, re.I)
            or re.search(r'\b(?:\d{1,3}\.){3}\d{1,3}\b', message)):
        message = '[redacted]'
    return code, message[:180]


def upstream_failure(reason, category, *, status=None, payload=None, until=None):
    global _LAST_UPSTREAM
    code, message = provider_details(payload)
    meta = dict(provider_code=code, provider_message=message,
                error_category=category, observed_at_utc=utc(time.time()))
    if until is not None:
        # Preserve 429 for callers relying on the effective cooldown status.
        result = blocked(until, upstream_http_status=status, **meta)
    else:
        result = failure(reason, http_status=status, **meta)
    _LAST_UPSTREAM = {**meta, 'http_status': status, 'status': 'DATA_ERROR'}
    log = {k: result[k] for k in ('http_status', 'provider_code', 'provider_message',
                                   'error_category', 'observed_at_utc')}
    if until is not None:
        log.update(upstream_http_status=status, retry_after_seconds=result['retry_after_seconds'])
    _LOG.warning('kucoin_spot_upstream %s', json.dumps(log, ensure_ascii=True))
    return result


def upstream_category(status, payload):
    code, message = provider_details(payload)
    if message and re.search(r'jurisdiction|geograph|restricted region|restricted location', message, re.I):
        return 'REGIONAL_RESTRICTION'
    if status in (401, 403, 451) or code in ('400001', '400004', '400005', '400006', '400007'):
        return 'ACCESS_DENIED'
    if (status is not None and 500 <= status < 600) or (code and len(code)==6 and code.startswith('5')):
        return 'UPSTREAM_UNAVAILABLE'
    return 'PROVIDER_REJECTION'


def spot_health():
    """Passive process-local diagnosis. No upstream call, even on cold start."""
    observed = _LAST_UPSTREAM
    if observed is None:
        return {'status': 'NOT_CHECKED'}
    age = time.time() - dt.datetime.fromisoformat(observed['observed_at_utc']).timestamp()
    public_status = {key: value for key, value in observed.items() if key != 'provider_message'}
    return {**public_status, 'status': observed['status'] if -30 <= age <= 180 else 'STALE'}


def validate(payload,now=None):
    now=time.time() if now is None else now
    if not isinstance(payload,dict) or provider_details(payload)[0] != '200000':raise ValueError('KuCoin API status not OK')
    data=payload['data'];timestamp=float(data['time'])/1000
    if not math.isfinite(timestamp) or not -30<=now-timestamp<=180:raise ValueError('Stale or future KuCoin snapshot')
    rows=data['ticker']
    if not isinstance(rows,list):raise ValueError('Invalid ticker list')
    wanted={s[:-4]+'-USDT':s for s in SYMBOLS};quotes={}
    def positive(v):
        if isinstance(v,bool):raise ValueError('Invalid quote')
        n=float(v)
        if not math.isfinite(n) or n<=0:raise ValueError('Invalid quote')
        return n
    for row in rows:
        if not isinstance(row,dict):raise ValueError('Invalid ticker record')
        symbol=row.get('symbol')
        if symbol not in wanted:continue
        canonical=wanted[symbol]
        if canonical in quotes:raise ValueError('Duplicate KuCoin symbol')
        px,bid,ask=(positive(row[k]) for k in ('last','buy','sell'))
        if bid>ask:raise ValueError('Crossed market')
        quotes[canonical]=dict(symbol=canonical,exchange_symbol=symbol,price=str(row['last']),best_bid=str(row['buy']),best_ask=str(row['sell']),spread_pct=100*(ask-bid)/((bid+ask)/2),source='KuCoin Spot',as_observed_utc=utc(timestamp))
    missing=set(SYMBOLS)-quotes.keys()
    if missing:raise ValueError('Missing KuCoin pairs: '+','.join(sorted(missing)))
    return dict(status='OK',source='KuCoin Spot',provider='KUCOIN',as_observed_utc=utc(timestamp),records=[quotes[s] for s in SYMBOLS],atomic=False,note='Public allTickers snapshot time; not an individual trade timestamp. KuCoin prices may differ from Binance; no account access.')

def spot_prices(symbols=None):
    global _CACHE, _LAST_UPSTREAM
    if symbols is not None and (not isinstance(symbols,list) or not symbols
            or any(not isinstance(s,str) or s not in SYMBOLS for s in symbols)
            or len(set(symbols))!=len(symbols)):
        return failure('Unsupported symbols; use unique Kairos TOKENUSDT pairs')
    selected=symbols or SYMBOLS
    with _LOCK:
        if (_CACHE and time.monotonic()-_CACHE[0]<60
                and -30<=time.time()-dt.datetime.fromisoformat(_CACHE[1]['as_observed_utc']).timestamp()<=180):
            result=copy.deepcopy(_CACHE[1])
        else:
            until=cooldown()
            if until>time.time():
                return blocked(until, provider_code=None, provider_message=None,
                               error_category='RATE_LIMIT', observed_at_utc=utc(time.time()))
            status = None
            payload = None
            try:
                req=urllib.request.Request(URL,headers={'User-Agent':'KairosKuCoin/1.2.0','Accept':'application/json'})
                with urllib.request.urlopen(req,timeout=12) as response:
                    status=response.status
                    body=response.read(8*1024*1024+1)
                    if len(body)>8*1024*1024:
                        return upstream_failure('Response too large', 'INVALID_RESPONSE', status=status)
                    try:
                        payload=json.loads(body)
                    except (ValueError, UnicodeError):
                        return upstream_failure('Invalid KuCoin JSON', 'INVALID_RESPONSE', status=status)
                    if provider_details(payload)[0]=='429000':
                        until=retry_deadline(response.headers,time.time())
                        cooldown(until)
                        return upstream_failure('KuCoin API rate limit', 'RATE_LIMIT',
                                                status=status, payload=payload, until=until)
                if isinstance(payload,dict) and 'code' in payload and provider_details(payload)[0] != '200000':
                    return upstream_failure('KuCoin API status not OK', upstream_category(status,payload),
                                            status=status, payload=payload)
                try:
                    result=validate(payload)
                except (ValueError,KeyError,TypeError,OverflowError):
                    return upstream_failure('KuCoin quote validation failed', 'INVALID_DATA',
                                            status=status, payload=payload)
                _CACHE=(time.monotonic(),copy.deepcopy(result))
                _LAST_UPSTREAM = dict(status='OK', http_status=status, provider_code=provider_details(payload)[0],
                                      observed_at_utc=result['as_observed_utc'])
            except urllib.error.HTTPError as exc:
                try:
                    with exc:
                        payload=json.loads(exc.read(4096))
                except (ValueError, UnicodeError, OSError, AttributeError):
                    payload=None
                if exc.code in (418,429) or provider_details(payload)[0]=='429000':
                    until=retry_deadline(exc.headers,time.time())
                    cooldown(until)
                    return upstream_failure('KuCoin HTTP rate limit', 'RATE_LIMIT',
                                            status=exc.code, payload=payload, until=until)
                return upstream_failure('KuCoin upstream HTTP error', upstream_category(exc.code,payload),
                                        status=exc.code, payload=payload)
            except (OSError,TimeoutError):
                return upstream_failure('KuCoin network unavailable', 'NETWORK')
            except (ValueError,TypeError,OverflowError):
                return upstream_failure('Invalid KuCoin response', 'INVALID_RESPONSE', status=status)
        result['records']=[r for r in result['records'] if r['symbol'] in selected]
        return result
