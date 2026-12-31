#!/usr/bin/env python3
"""每天抓全台股（上市＋上櫃，含 ETF）的收盤價與近期除權息，輸出 data/market.json 給 App 讀取。

資料來源（都是官方公開資料，只用 Python 標準函式庫）：
- 上市收盤價：證交所「每日收盤行情」MI_INDEX；抓不到再用證交所 OpenAPI STOCK_DAY_ALL。
- 上櫃收盤價：櫃買中心「上櫃股票行情」dailyQ；抓不到再用櫃買 OpenAPI。
- 除權息：證交所 OpenAPI「除權除息預告表」TWT48U_ALL、櫃買 OpenAPI 除權息預告。官方預告沒有發放日，
  近期還沒有發放日的，到 Yahoo股市股利政策頁補上；舊資料裡已有的發放日會保留。

規則：
- 只有拿到「比舊資料新」的交易日收盤價才更新股價；拿到的還是舊的一天就保留原本股價。
- 除權息保留除息日在 60 天前到未來的每一筆，新的預告與舊資料合併。
"""
import datetime, html, json, os, re, sys, time, urllib.request

TW = datetime.timezone(datetime.timedelta(hours=8))
NOW = datetime.datetime.now(TW)
TODAY = NOW.date()
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
OUT = os.path.join(ROOT, 'data', 'market.json')
UA = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36',
      'Accept': 'application/json, text/plain, */*'}
# 只收股票與 ETF：4 碼個股、00 開頭的 ETF（含 00400A、00679B 這類），排除 6 碼的權證等
CODE_RE = re.compile(r'^(?:\d{4}[A-Z]?|00\d{2,4}[A-Z]?)$')
log = []


def say(msg):
    print(msg, flush=True)
    log.append(msg)


def get_json(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode('utf-8-sig'))
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (i + 1))
    raise last


def num(v):
    """'1,234.50' → 1234.5；'--'、'' 或無法解析 → None"""
    if v is None:
        return None
    s = html.unescape(re.sub(r'<[^>]*>', '', str(v))).replace(',', '').replace('＋', '+').replace('－', '-').strip()
    if s in ('', '--', '---', '-', 'X', '除權', '除息', '除權息'):
        return None
    try:
        return float(s)
    except ValueError:
        m = re.search(r'[-+]?\d+(?:\.\d+)?', s)
        return float(m.group()) if m else None


def roc_to_iso(s):
    """民國日期 1151123 / 115/11/23 / 115-11-23 / 西元 2026/11/23 → 2026-11-23"""
    s = str(s or '').strip()
    m = re.match(r'^(\d{2,4})[/\-.年]?(\d{1,2})[/\-.月]?(\d{1,2})日?$', s) if not s.isdigit() else None
    if s.isdigit():
        if len(s) == 8:
            y, mo, d = int(s[:4]), int(s[4:6]), int(s[6:])
        elif len(s) in (6, 7):
            y, mo, d = int(s[:-4]), int(s[-4:-2]), int(s[-2:])
        else:
            return None
    elif m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        return None
    if y < 1911:
        y += 1911
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return None


def pick(row, *keys):
    for k in keys:
        if k in row and row[k] not in (None, ''):
            return row[k]
    return None


def clean_name(n):
    return re.sub(r'\*+$', '', str(n or '').strip())


# ---------------- 收盤價 ----------------

IDX = {}  # 加權指數收盤（App 總覽「大盤」分頁用）


def grab_taiex(tables, day):
    # MI_INDEX 的「價格指數」表：指數／收盤指數／漲跌(+/-)／漲跌點數
    for t in tables:
        f = t.get('fields') or []
        if '指數' not in f or '收盤指數' not in f:
            continue
        iname, iclose = f.index('指數'), f.index('收盤指數')
        isg = f.index('漲跌(+/-)') if '漲跌(+/-)' in f else None
        ipt = f.index('漲跌點數') if '漲跌點數' in f else None
        for r in t.get('data') or []:
            if '發行量加權股價指數' in str(r[iname]) and '報酬' not in str(r[iname]):
                close = num(r[iclose])
                if close is None:
                    continue
                chg = num(r[ipt]) if ipt is not None else 0.0
                if isg is not None and '-' in re.sub(r'<[^>]*>', '', str(r[isg])):
                    chg = -abs(chg or 0.0)
                IDX['TAIEX'] = {'close': close, 'chg': round(chg or 0.0, 2), 'date': day.isoformat()}
                return


def twse_mi_index(day):
    url = f'https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={day:%Y%m%d}&type=ALLBUT0999&response=json'
    j = get_json(url)
    if j.get('stat') != 'OK':
        raise RuntimeError(f"stat={j.get('stat')}")
    tables = j.get('tables') or []
    if not tables and j.get('fields9'):
        tables = [{'fields': j['fields9'], 'data': j.get('data9') or []}]
    try:
        grab_taiex(tables, day)
    except Exception as e:  # noqa: BLE001
        say(f'加權指數解析失敗：{e}')
    out = {}
    for t in tables:
        f = t.get('fields') or []
        if '證券代號' not in f or '收盤價' not in f:
            continue
        ic, inm, icl = f.index('證券代號'), f.index('證券名稱'), f.index('收盤價')
        isg = f.index('漲跌(+/-)') if '漲跌(+/-)' in f else None
        idf = f.index('漲跌價差') if '漲跌價差' in f else None
        for r in t.get('data') or []:
            code = str(r[ic]).strip().upper()
            close = num(r[icl])
            if not CODE_RE.match(code) or close is None:
                continue
            chg = num(r[idf]) if idf is not None else 0.0
            sign = re.sub(r'<[^>]*>', '', str(r[isg])) if isg is not None else ''
            if chg is not None and '-' in sign:
                chg = -abs(chg)
            out[code] = {'price': close, 'chg': round(chg or 0.0, 4), 'name': clean_name(r[inm])}
    if not out:
        raise RuntimeError('MI_INDEX 沒有個股資料')
    return day.isoformat(), out


def twse_openapi():
    j = get_json('https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL')
    out, dates = {}, set()
    for r in j:
        code = str(r.get('Code', '')).strip().upper()
        close = num(r.get('ClosingPrice'))
        if not CODE_RE.match(code) or close is None:
            continue
        d = roc_to_iso(r.get('Date'))
        if d:
            dates.add(d)
        out[code] = {'price': close, 'chg': round(num(r.get('Change')) or 0.0, 4), 'name': clean_name(r.get('Name'))}
    if not out:
        raise RuntimeError('STOCK_DAY_ALL 沒有資料')
    return (max(dates) if dates else None), out


def tpex_daily(day):
    url = f'https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQ?date={day:%Y/%m/%d}&response=json'
    j = get_json(url)
    tables = j.get('tables') or []
    out = {}
    for t in tables:
        f = t.get('fields') or []
        if '代號' not in f or '收盤' not in f:
            continue
        ic, inm, icl = f.index('代號'), f.index('名稱'), f.index('收盤')
        idf = f.index('漲跌') if '漲跌' in f else None
        for r in t.get('data') or []:
            code = str(r[ic]).strip().upper()
            close = num(r[icl])
            if not CODE_RE.match(code) or close is None:
                continue
            out[code] = {'price': close, 'chg': round(num(r[idf]) or 0.0, 4) if idf is not None else 0.0, 'name': clean_name(r[inm])}
    if not out:
        raise RuntimeError(f"dailyQ 沒有資料（stat={j.get('stat')}）")
    d = roc_to_iso(j.get('date')) or day.isoformat()
    return d, out


def tpex_openapi():
    j = get_json('https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes')
    out, dates = {}, set()
    for r in j:
        code = str(pick(r, 'SecuritiesCompanyCode', 'Code') or '').strip().upper()
        close = num(pick(r, 'Close', 'ClosingPrice'))
        if not CODE_RE.match(code) or close is None:
            continue
        d = roc_to_iso(r.get('Date'))
        if d:
            dates.add(d)
        out[code] = {'price': close, 'chg': round(num(r.get('Change')) or 0.0, 4), 'name': clean_name(pick(r, 'CompanyName', 'Name'))}
    if not out:
        raise RuntimeError('tpex openapi 沒有資料')
    return (max(dates) if dates else None), out


def fetch_market(label, primary, fallback):
    best = (None, {})
    for name, fn in (('主要', primary), ('備援', fallback)):
        try:
            d, data = fn()
            say(f'{label}{name}來源：{d}，{len(data)} 檔')
            if d and (best[0] is None or d > best[0]):
                best = (d, data)
            if d == TODAY.isoformat():
                break
        except Exception as e:  # noqa: BLE001
            say(f'{label}{name}來源失敗：{e}')
    return best


# ---------------- 除權息 ----------------

def twse_events():
    j = get_json('https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL')
    out = []
    for r in j:
        code = str(r.get('Code', '')).strip().upper()
        ex = roc_to_iso(r.get('Date'))
        if not CODE_RE.match(code) or not ex:
            continue
        cash = num(r.get('CashDividend'))
        ratio = num(r.get('StockDividendRatio'))  # 每股配股比率（股）
        out.append((code, ex, cash, ratio))
    return out


def tpex_events():
    j = get_json('https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost')
    out = []
    for r in j:
        code = str(pick(r, 'SecuritiesCompanyCode', 'Code', 'StockCode') or '').strip().upper()
        ex = roc_to_iso(pick(r, 'ExRightsExDividendDate', 'ExDividendDate', 'ExRightDate', 'Date'))
        if not CODE_RE.match(code) or not ex:
            continue
        cash = num(pick(r, 'CashDividend', 'CashDividendPerShare'))
        ratio = num(pick(r, 'StockDividendRatio', 'StockDividend'))
        out.append((code, ex, cash, ratio))
    return out


def merge_events(old, rows):
    keep_from = (TODAY - datetime.timedelta(days=60)).isoformat()
    ev = {}
    for code, lst in (old or {}).items():
        for e in lst or []:
            if e.get('ex', '') >= keep_from:
                ev.setdefault(code, {})[e['ex']] = dict(e)
    added = 0
    for code, ex, cash, ratio in rows:
        if ex < keep_from:
            continue
        e = ev.setdefault(code, {}).get(ex)
        # App 的股票股利以「每股幾元」表示（配股率 × 10）
        stock = round(ratio * 10, 6) if ratio else 0
        if e is None:
            if cash is None and not stock:
                continue  # 金額還沒公布
            ev[code][ex] = {'ex': ex, 'cash': cash or 0, 'stock': stock}
            added += 1
        else:
            if cash is not None:
                e['cash'] = cash
            if stock:
                e['stock'] = stock
    return {c: sorted(d.values(), key=lambda x: x['ex']) for c, d in ev.items() if d}, added


# ---------------- 發放日（Yahoo股市股利政策、MoneyDJ ETF 配息紀錄） ----------------

def get_text(url):
    req = urllib.request.Request(url, headers={**UA, 'Accept': 'text/html,application/xhtml+xml'})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode('utf-8', 'replace')


def grab_json(h, key, open_ch, close_ch):
    i = h.find(key)
    if i < 0:
        return None
    i += len(key) - 1
    dep, instr, j = 0, False, i
    while j < len(h):
        c = h[j]
        if instr:
            if c == '\\':
                j += 1
            elif c == '"':
                instr = False
        elif c == '"':
            instr = True
        elif c == open_ch:
            dep += 1
        elif c == close_ch:
            dep -= 1
            if dep == 0:
                return json.loads(h[i:j + 1])
        j += 1
    return None


def iso(s):
    m = re.search(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', str(s or ''))
    return f'{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}' if m else None


def yahoo_dividends(code, otc=False):
    """回傳 [{ex, cash, stock, pay}]；Yahoo 股利政策頁內嵌的 dividends 資料"""
    for suf in (('.TWO', '.TW') if otc else ('.TW', '.TWO')):
        try:
            h = get_text(f'https://tw.stock.yahoo.com/quote/{code}{suf}/dividend')
        except Exception:  # noqa: BLE001
            continue
        lst = grab_json(h, '"dividends":[', '[', ']')
        if lst is None:
            continue
        out = {}
        for x in lst:
            if x.get('recordType') == 'YEAR':
                continue
            xd, xr = x.get('exDividend') or {}, x.get('exRight') or {}
            ex = iso(x.get('exDate')) or iso(xd.get('date')) or iso(xr.get('date'))
            cash, stock = num((xd.get('cash') or {}).get('raw') if isinstance(xd.get('cash'), dict) else xd.get('cash')), num((xr.get('stock') or {}).get('raw') if isinstance(xr.get('stock'), dict) else xr.get('stock'))
            if not ex or not (cash or stock):
                continue
            e = out.setdefault(ex, {'ex': ex, 'cash': 0, 'stock': 0})
            e['cash'] = round(e['cash'] + (cash or 0), 6)
            e['stock'] = round(e['stock'] + (stock or 0), 6)
            pay = iso(xd.get('cashPayDate')) or iso(xr.get('stockPayDate'))
            if pay:
                e['pay'] = pay
        return list(out.values())
    raise RuntimeError('Yahoo 找不到股利資料')


def moneydj_dividends(code):
    """ETF：MoneyDJ 配息紀錄（除息日、發放日、配息金額）"""
    h = get_text(f'https://www.moneydj.com/etf/x/basic/basic0005.xdjhtm?etfid={code.lower()}.tw')
    out = []
    for tb in re.findall(r'<table[^>]*>(.*?)</table>', h, re.S):
        if '除息日' not in tb or '發放日' not in tb:
            continue
        rows = re.findall(r'<tr[^>]*>(.*?)</tr>', tb, re.S)
        head = None
        for r in rows:
            cells = [html.unescape(re.sub(r'<[^>]*>', '', c)).strip() for c in re.findall(r'<t[hd][^>]*>(.*?)</t[hd]>', r, re.S)]
            if head is None:
                if '除息日' in cells:
                    head = cells
                continue
            if len(cells) < len(head):
                continue
            row = dict(zip(head, cells))
            ex, pay = iso(row.get('除息日')), iso(row.get('發放日'))
            cash = num(next((v for k, v in row.items() if '配息金額' in k or k in ('配息', '每單位配息')), None))
            if ex and cash:
                e = {'ex': ex, 'cash': cash, 'stock': 0}
                if pay:
                    e['pay'] = pay
                out.append(e)
    if not out:
        raise RuntimeError('MoneyDJ 找不到配息紀錄')
    return out


def fill_details(events, prices, otc_codes):
    """補發放日：除息日在 7 天前之後、還沒有發放日的股票都查一次；每週一另外掃全部 ETF，補上已公告但還沒進官方預告表的配息"""
    since = (TODAY - datetime.timedelta(days=7)).isoformat()
    targets = {c for c, lst in events.items() if any(e['ex'] >= since and not e.get('pay') for e in lst)}
    weekly = (TODAY.weekday() == 0 and NOW.hour < 17) or os.environ.get('FULL_SCAN') == 'true'
    if weekly:
        targets |= {c for c in prices if c.startswith('00')}
    filled = added = fails = 0
    for code in sorted(targets):
        got = None
        try:
            got = yahoo_dividends(code, code in otc_codes)
        except Exception:  # noqa: BLE001
            if code.startswith('00'):
                try:
                    got = moneydj_dividends(code)
                except Exception:  # noqa: BLE001
                    pass
        if got is None:
            fails += 1
            continue
        cur = {e['ex']: e for e in events.get(code, [])}
        for g in got:
            if g['ex'] < since:
                continue
            e = cur.get(g['ex'])
            if e is None:
                cur[g['ex']] = g
                added += 1
            elif g.get('pay') and not e.get('pay'):
                e['pay'] = g['pay']
                filled += 1
        if cur:
            events[code] = sorted(cur.values(), key=lambda x: x['ex'])
        time.sleep(0.4)
    say(f'發放日補齊：查 {len(targets)} 檔（{"含每週 ETF 掃描" if weekly else "只查缺發放日的"}），補發放日 {filled} 筆、新增配息 {added} 筆、查不到 {fails} 檔')
    return events


# ---------------- 匯率（台灣銀行牌告，即期買入與賣出的中價） ----------------

def bot_gold():
    """台灣銀行黃金存摺牌價（每公克台幣）：本行買入／本行賣出，取每月日牌價表最新一天"""
    rows = []
    for back in (0, 1):  # 這個月＋上個月（月初只有一兩天時，前一天在上個月）
        y, m = TODAY.year, TODAY.month - back
        if m == 0:
            y, m = y - 1, 12
        req = urllib.request.Request(f'https://rate.bot.com.tw/gold/chart/{y}-{m:02d}/TWD', headers={**UA, 'Accept': 'text/html,*/*'})
        with urllib.request.urlopen(req, timeout=40) as r:
            html = r.read().decode('utf-8', 'replace')
        text = re.sub(r'<[^>]+>', ' ', html)
        for d, b, sl in re.findall(r'(20\d\d/\d\d/\d\d)\s+新台幣\s*\(TWD\)\s+1\s*公克\s+([\d,]+(?:\.\d+)?)\s+([\d,]+(?:\.\d+)?)', text):
            rows.append((d.replace('/', '-'), num(b), num(sl)))
        if len(rows) >= 2:
            break
    rows = sorted({r[0]: r for r in rows if r[1] and r[2]}.values(), reverse=True)
    if not rows:
        raise RuntimeError('台銀黃金牌價解析不到資料')
    d, b, sl = rows[0]
    out = {'date': d, 'buy': b, 'sell': sl, 'src': '台銀黃金存摺'}
    if len(rows) > 1:
        out['prev'] = rows[1][1]
    return out


def tpex_gold():
    """備援：櫃買中心黃金現貨當日行情（AU9901 臺銀金，台銀當造市商；沒有時用 AU9902 一銀金）
    報價單位是「台錢」(3.75 公克)，換算成每公克；買價≈本行買入、賣價≈本行賣出"""
    rows = get_json('https://www.tpex.org.tw/openapi/v1/tpex_gold_latest')
    by = {r.get('GoldCode'): r for r in rows or []}
    for code, name in (('AU9901', '櫃買臺銀金'), ('AU9902', '櫃買一銀金')):
        r = by.get(code)
        if not r:
            continue
        b, sl = num(r.get('QuotedBuyingB.Price')), num(r.get('QuotedSellingS.Price'))
        if not (b and sl):  # 沒有造市報價時改用前一日報價
            b, sl = num(r.get('QuotedBuyingPrePrice')), num(r.get('QuotedSellingPrePrice'))
        if not (b and sl):
            continue
        d = str(r.get('Date') or '')
        date = f'{int(d[:-4]) + 1911}-{d[-4:-2]}-{d[-2:]}' if len(d) >= 7 else TODAY.isoformat()
        out = {'date': date, 'buy': round(b / 3.75), 'sell': round(sl / 3.75), 'src': name}
        pb = num(r.get('QuotedBuyingPrePrice'))
        if pb:
            out['prev'] = round(pb / 3.75)
        return out
    raise RuntimeError('櫃買黃金現貨沒有報價')


def bot_fx():
    req = urllib.request.Request('https://rate.bot.com.tw/xrt/flcsv/0/day', headers={**UA, 'Accept': 'text/csv,*/*'})
    with urllib.request.urlopen(req, timeout=40) as r:
        raw = r.read()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('big5', 'replace')
    out = {}
    for line in text.splitlines():
        cols = [c.strip() for c in line.split(',')]
        if not cols or cols[0] not in ('USD', 'JPY', 'CNY'):
            continue
        try:
            b = cols.index('本行買入') if '本行買入' in cols else 1
            sidx = cols.index('本行賣出') if '本行賣出' in cols else 11
            buy, sell = num(cols[b + 2]), num(cols[sidx + 2])  # 現金、即期 → 取即期
        except (ValueError, IndexError):
            continue
        if buy and sell:
            out[cols[0]] = round((buy + sell) / 2, 4)
    if 'USD' not in out or 'JPY' not in out:
        say('  台灣銀行回傳開頭：' + text[:160].replace('\n', ' | '))
        return er_api_fx()
    out['date'] = TODAY.isoformat()
    out['src'] = '台銀即期'
    return out


def er_api_fx():
    """備援：open.er-api.com（免費、免金鑰的每日匯率）"""
    j = get_json('https://open.er-api.com/v6/latest/TWD')
    r = j.get('rates') or {}
    if not r.get('USD') or not r.get('JPY'):
        raise RuntimeError('備援匯率也抓不到')
    out = {'USD': round(1 / r['USD'], 4), 'JPY': round(1 / r['JPY'], 5), 'date': TODAY.isoformat(), 'src': '國際匯率'}
    if r.get('CNY'):
        out['CNY'] = round(1 / r['CNY'], 4)
    return out


# ---------------- 日股：只抓 Firestore「jpwatch」裡有人持有的日股 ----------------
JP_RE = re.compile(r'^(\d{3}[0-9A-Z]\.T|[0-9A-Z]{8}\.F)$')  # .F＝日本投資信託（協會代號）
JST = datetime.timezone(datetime.timedelta(hours=9))


def jp_watch():
    env = os.environ.get('JP_CODES')
    if env:
        return sorted({c.strip().upper() for c in env.split(',') if JP_RE.match(c.strip().upper())})
    return sorted(c for c in watch_field('codes') if JP_RE.match(c))


_WATCH_DOCS = None


def watch_docs():
    # 彙整每位使用者 jpwatch/{uid}：codes＝持有的日股代號、track＝大盤比較的追蹤代號（只有代號，沒有股數金額）
    global _WATCH_DOCS
    if _WATCH_DOCS is not None:
        return _WATCH_DOCS
    with open(os.path.join(ROOT, 'firebase-config.js'), encoding='utf-8') as f:
        cfg = f.read()
    pid = re.search(r'projectId:\s*"([^"]+)"', cfg).group(1)
    key = re.search(r'apiKey:\s*"([^"]+)"', cfg).group(1)
    docs, token = [], ''
    for _ in range(50):
        url = f'https://firestore.googleapis.com/v1/projects/{pid}/databases/(default)/documents/jpwatch?pageSize=300&key={key}'
        d = get_json(url + (f'&pageToken={token}' if token else ''), tries=2)
        docs += [doc.get('fields') or {} for doc in d.get('documents') or []]
        token = d.get('nextPageToken')
        if not token:
            break
    _WATCH_DOCS = docs
    return docs


def watch_field(name):
    out = set()
    for fields in watch_docs():
        for v in ((fields.get(name) or {}).get('arrayValue') or {}).get('values') or []:
            c = v.get('stringValue', '').strip().upper()
            if c:
                out.add(c)
    return out


# ---------------- 大盤比較：追蹤股票的掛牌資料（每檔只查一次，存在 data/listing.json） ----------------
LISTING_OUT = os.path.join(ROOT, 'data', 'listing.json')
TRACK_RE = re.compile(r'^[0-9][0-9A-Z]{3,5}$')


def finmind(code):
    url = f'https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockPrice&data_id={code}&start_date=1990-01-01'
    j = get_json(url, tries=2)
    if j.get('status') != 200:
        raise RuntimeError(j.get('msg') or 'FinMind')
    return [r for r in j.get('data') or [] if (r.get('close') or 0) > 0]


def update_listing():
    try:
        with open(LISTING_OUT, encoding='utf-8') as f:
            old = json.load(f)
    except Exception:  # noqa: BLE001
        old = {}
    codes = dict(old.get('codes') or {})
    try:
        track = sorted(c for c in watch_field('track') if TRACK_RE.match(c))
    except Exception as e:  # noqa: BLE001
        say(f'讀取大盤比較追蹤清單失敗：{e}')
        return
    need = [c for c in track if c not in codes][:30]
    say(f'大盤比較追蹤 {len(track)} 檔，需要補掛牌資料 {len(need)} 檔')
    if not need:
        return
    try:
        ix = finmind('TAIEX')
    except Exception as e:  # noqa: BLE001
        say(f'加權指數歷史資料抓取失敗：{e}')
        return
    ix_first = ix[0]['date']

    def ix_at(d):
        v = None
        for r in ix:
            if r['date'] > d:
                break
            v = r['close']
        return v
    for c in need:
        try:
            rows = finmind(c)
            if not rows:
                say(f'  {c}：查無資料')
                continue
            first = rows[0]
            a = next((r for r in rows if r['date'] >= ix_first), None)
            if not a:
                continue
            codes[c] = {'listed': first['date'], 'close': first['close'], 'ref': round(first['close'] - (first.get('spread') or 0), 2),
                        'a': [a['date'], a['close']], 'ix': ix_at(a['date'])}
            say(f"  {c}：{first['date']} 掛牌，收 {first['close']}，比較起點 {a['date']} 指數 {codes[c]['ix']}")
            time.sleep(1)
        except Exception as e:  # noqa: BLE001
            say(f'  {c}：抓取失敗 {e}')
    data = {'updated': NOW.strftime('%Y-%m-%d %H:%M'), 'source': 'FinMind（每檔只查一次）', 'codes': dict(sorted(codes.items()))}
    if data['codes'] != (old.get('codes') or {}):
        with open(LISTING_OUT, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
        say(f'已寫入掛牌資料：共 {len(codes)} 檔')


def jp_name(code):
    try:
        t = get_text(f'https://finance.yahoo.co.jp/quote/{code[:-2] if code.endswith(".F") else code}')
        m = re.search(r'<title>([^<【]+)【', t)
        if m:
            n = html.unescape(m.group(1)).replace('(株)', '').replace('（株）', '').strip()
            if n:
                return n[:32] if code.endswith('.F') else n[:20]
    except Exception as e:  # noqa: BLE001
        say(f'  {code} 名稱：{e}')
    return None


def jp_yahoo(code):
    d = get_json(f'https://query1.finance.yahoo.com/v8/finance/chart/{code}?range=7d&interval=1d', tries=2)
    r = d['chart']['result'][0]
    q = r['indicators']['quote'][0]
    rows = [(t, c) for t, c in zip(r.get('timestamp') or [], q.get('close') or []) if c is not None]
    if not rows:
        raise RuntimeError('沒有收盤價')
    t, c = rows[-1]
    prev = rows[-2][1] if len(rows) > 1 else r['meta'].get('chartPreviousClose') or c
    return {'price': round(c, 1), 'chg': round(c - prev, 1),
            'date': datetime.datetime.fromtimestamp(t, JST).date().isoformat(),
            'ename': r['meta'].get('shortName') or r['meta'].get('longName')}


def jp_fund(code):
    # 日本基金：Yahoo!ファイナンス 基金頁的基準價額（每萬口）、前日比、日期
    t = get_text(f'https://finance.yahoo.co.jp/quote/{code[:-2]}')
    i = t.find('_CommonPriceBoard__price')
    if i < 0:
        raise RuntimeError('找不到基準價額')
    txt = re.sub(r'<[^>]+>', '', t[i:i + 3000])
    m = re.search(r'([\d,]+(?:\.\d+)?)\s*前日比\s*([+\-−]?[\d,]+(?:\.\d+)?)', txt)
    if not m:
        raise RuntimeError('基準價額格式不符')
    price = float(m.group(1).replace(',', ''))
    chg = float(m.group(2).replace(',', '').replace('−', '-'))
    d = re.search(r'(\d{1,2})/(\d{1,2})', txt[m.end():])
    today = datetime.datetime.now(JST).date()
    if d:
        mo, dd = int(d.group(1)), int(d.group(2))
        y = today.year - (1 if mo > today.month else 0)
        date = datetime.date(y, mo, dd).isoformat()
    else:
        date = today.isoformat()
    return {'price': price, 'chg': chg, 'date': date}


def jp_stooq(code):
    t = get_text(f'https://stooq.com/q/l/?s={code[:-2].lower()}.jp&f=sd2c&h&e=csv')
    row = t.strip().splitlines()[-1].split(',')
    if len(row) < 3 or row[2] in ('N/D', ''):
        raise RuntimeError('沒有資料')
    return {'price': round(float(row[2]), 1), 'chg': 0, 'date': row[1]}


def fetch_jp(old_prices):
    try:
        codes = jp_watch()
    except Exception as e:  # noqa: BLE001
        say(f'日股清單讀取失敗（Firestore 規則還沒開放 jpwatch？）：{e}')
        return {}
    if not codes:
        say('日股：沒有人持有，略過')
        return {}
    out = {}
    for code in codes:
        q = None
        for fn in ((jp_fund,) if code.endswith('.F') else (jp_yahoo, jp_stooq)):
            try:
                q = fn(code)
                break
            except Exception as e:  # noqa: BLE001
                say(f'  {code} {fn.__name__}：{e}')
        if not q:
            continue
        old = old_prices.get(code) or {}
        name = old.get('name') or jp_name(code) or q.get('ename') or code
        out[code] = {'price': q['price'], 'chg': q['chg'], 'name': name, 'date': q['date']}
        time.sleep(0.5)
    say(f'日股：{len(out)}/{len(codes)} 檔 ' + '、'.join(f"{c} ¥{v['price']}" for c, v in out.items()))
    return out


def main():
    try:
        update_listing()
    except Exception as e:  # noqa: BLE001
        say(f'大盤比較掛牌資料失敗：{e}')
    try:
        with open(OUT, encoding='utf-8') as f:
            old = json.load(f)
    except Exception:  # noqa: BLE001
        old = {}
    days = [TODAY - datetime.timedelta(days=i) for i in range(0, 5)]

    def twse_primary():
        for d in days:
            if d.weekday() < 5:
                try:
                    return twse_mi_index(d)
                except Exception as e:  # noqa: BLE001
                    say(f'  MI_INDEX {d}：{e}')
        raise RuntimeError('近 5 天都沒有資料')

    def tpex_primary():
        for d in days:
            if d.weekday() < 5:
                try:
                    return tpex_daily(d)
                except Exception as e:  # noqa: BLE001
                    say(f'  dailyQ {d}：{e}')
        raise RuntimeError('近 5 天都沒有資料')

    d1, p1 = fetch_market('上市', twse_primary, twse_openapi)
    d2, p2 = fetch_market('上櫃', tpex_primary, tpex_openapi)

    old_date = old.get('date') or ''
    prices = dict(old.get('prices') or {})
    new_date = old_date
    for d, p in ((d1, p1), (d2, p2)):
        if d and p and d >= old_date:
            prices.update(p)
            new_date = max(new_date, d)
    price_changed = new_date != old_date
    index = dict(old.get('index') or {})
    if IDX.get('TAIEX') and IDX['TAIEX']['date'] >= (index.get('TAIEX') or {}).get('date', ''):
        if index.get('TAIEX') != IDX['TAIEX']:
            price_changed = True
        index['TAIEX'] = IDX['TAIEX']
        say(f"加權指數：{IDX['TAIEX']['date']} 收 {IDX['TAIEX']['close']}")
    else:
        say('這次沒抓到加權指數，沿用舊的')
    jp = fetch_jp(old.get('prices') or {})
    for c, q in jp.items():
        if (prices.get(c) or {}).get('date', '') <= q['date']:
            if prices.get(c) != q:
                price_changed = True
            prices[c] = q

    rows = []
    for label, fn in (('上市', twse_events), ('上櫃', tpex_events)):
        try:
            r = fn()
            say(f'{label}除權息預告：{len(r)} 筆')
            rows += r
        except Exception as e:  # noqa: BLE001
            say(f'{label}除權息預告失敗：{e}')
    events, added = merge_events(old.get('events'), rows)
    try:
        events = fill_details(events, prices, set(p2))
    except Exception as e:  # noqa: BLE001
        say(f'補發放日失敗：{e}')
    say(f'除權息合計 {sum(len(v) for v in events.values())} 筆（新增 {added}）')

    fx = old.get('fx')
    fx_prev = old.get('fx_prev')
    try:
        new_fx = bot_fx()
        if not fx or {k: v for k, v in new_fx.items() if k != 'date'} != {k: v for k, v in fx.items() if k != 'date'}:
            if fx and str(fx.get('date', ''))[:10] != str(new_fx.get('date', ''))[:10]:
                fx_prev = {k: fx[k] for k in ('USD', 'JPY', 'CNY', 'date') if k in fx}  # 前一天的匯率，App 用來顯示漲跌
            fx = new_fx
        say(f"匯率：1 USD = {new_fx['USD']}、1 JPY = {new_fx['JPY']} 新台幣")
    except Exception as e:  # noqa: BLE001
        say(f'匯率抓取失敗，沿用舊的：{e}')
    gold = old.get('gold')
    try:
        try:
            new_gold = bot_gold()
        except Exception as e:  # noqa: BLE001  台銀常擋國外主機（GitHub），改用櫃買中心
            say(f'台銀黃金牌價抓不到（{e}），改用櫃買中心黃金現貨')
            new_gold = tpex_gold()
        if new_gold != gold:
            price_changed = True
        gold = new_gold
        say(f"黃金（{gold['src']}）：{gold['date']} 買入 {gold['buy']}、賣出 {gold['sell']}（每公克）")
    except Exception as e:  # noqa: BLE001
        say(f'黃金牌價抓取失敗，沿用舊的：{e}')
    if not prices:
        say('沒有任何股價資料，不寫入')
        sys.exit(1)
    data = {
        'date': new_date,
        'updated': NOW.strftime('%Y-%m-%d %H:%M'),
        'source': '臺灣證券交易所、櫃買中心',
        'sources': {'股價': f'上市 {d1 or "無"}、上櫃 {d2 or "無"}，共 {len(prices)} 檔', '除權息': '證交所、櫃買中心預告表；發放日：Yahoo股市、MoneyDJ'},
        'prices': dict(sorted(prices.items())),
        'index': index,
        'events': dict(sorted(events.items())),
        'fx': fx,
        'fx_prev': fx_prev,
        'gold': gold,
    }
    if not price_changed and data['events'] == (old.get('events') or {}) and fx == old.get('fx'):
        say(f'股價仍是 {old_date}，除權息也沒有變動，不更新')
        return
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    say(f'已寫入：股價日期 {new_date}，{len(prices)} 檔')


if __name__ == '__main__':
    main()
