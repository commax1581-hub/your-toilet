"""좌표 변환 — 카카오 주소검색(+ 장소검색 보조)으로 화장실마다 위도·경도와 좌표 정확도를 붙인다.
주소 후보 순서: 도로명주소 API 정규주소(정상일 때) → 원본 도로명 → 원본 지번. 가장 정확한 결과를 채택.
시도로 시작하지 않는 주소에는 자치단체를 앞에 붙여 묻고(queries), 결과가 배정 시도 밖이면 버린다(region_ok) — T38.
시도는 늘 보고, 시군구는 우리가 지역을 붙여 물은 결과와 장소검색(P) 결과에만 요구한다 —
**시군구는 이름이 아니라 코드 묶음이 겹치는지로** 본다 — 공통지식 `기준자료/행정구역/regions.py`의
`codes_of`가 옛 이름을 새 코드 묶음으로 바꿔 준다(옛 서구 → 서해구·검단구). 이름으로도, 코드 하나끼리도 안 된다.
버그이력 T38 · 공통 표본 `공통지식/기준자료/지역관문/`(14줄).
좌표 정확도 (카카오 address_type 기준):
  A 건물  ROAD_ADDR — 건물 위치
  B 필지  REGION_ADDR — 번지(필지) 위치. 건물 없는 공원·야외 화장실. '산' 번지는 넓어서 B산으로 따로
  P 장소  주소가 C 이하일 때 장소검색(시군구 + 화장실명)으로 찾은 곳 — 이름 비슷·시군구 안·C 위치 3km 안일 때만
  C 대략  ROAD(도로 가운데)·REGION(동·리 중심) — 수백 m~수 km 오차, 지도에 '위치 대략' 표시
  X 실패
결과: data/processed/toilets_geo.csv, 캐시 data/processed/kakao_cache.json
실행: python geocode_toilets.py [--limit N]
설계: ../공통지식/모듈/공공데이터-파이프라인.md 6장(좌표 보정 절차)
"""
import argparse, json, math, re, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path
import pandas as pd
import requests
from addr_util import clean, env

ROOT = Path(__file__).parent
P = ROOT / 'data' / 'processed'
CACHE_PATH = P / 'kakao_cache.json'
BASE = 'https://dapi.kakao.com/v2/local/search/'
WORKERS = 6
GRADE = {'ROAD_ADDR': 'A', 'REGION_ADDR': 'B', 'ROAD': 'C', 'REGION': 'C'}
ORDER = {'A': 0, 'B': 1, 'B산': 2, 'P': 3, 'C': 4, 'X': 5}
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

H = {'Authorization': 'KakaoAK ' + env('KAKAO_REST_KEY')}
_lock = threading.Lock()
_cache = json.loads(CACHE_PATH.read_text(encoding='utf-8')) if CACHE_PATH.exists() else {}


def save_cache():
    with _lock:
        CACHE_PATH.write_text(json.dumps(_cache, ensure_ascii=False), encoding='utf-8')


def kakao(kind, query, **extra):
    ck = f'{kind}|{query}|{json.dumps(extra, sort_keys=True)}'
    with _lock:
        if ck in _cache:
            return _cache[ck]
    for attempt in range(4):
        try:
            r = requests.get(BASE + kind + '.json', headers=H, params={'query': query, **extra}, timeout=10)
            if r.status_code == 200:
                docs = r.json()['documents']
                with _lock:
                    _cache[ck] = docs
                return docs
            if r.status_code == 429:
                time.sleep(3 * (attempt + 1)); continue
            print('카카오 오류', r.status_code, r.text[:120], flush=True)
            return None
        except requests.RequestException:
            time.sleep(2)
    return None


def dist_m(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(h))


def core(name):
    """이름 비교용 — 화장실·공중·개방 등 흔한 말과 괄호 제거"""
    n = re.sub(r'\([^)]*\)|\[[^\]]*\]', '', str(name))
    n = re.sub(r'공중|개방|간이|이동|화장실|남자|여자|남녀|공용|\s', '', n)
    n = re.sub(r'(입구|앞|옆|내|\d+)$', '', n)        # '○○공원 입구', '한재골 3' → 장소 이름만
    return n.replace('근린공원', '공원')


def by_address(q):
    docs = kakao('address', q, size=1) if q else []
    if not docs:
        return None
    d = docs[0]
    g = GRADE.get(d['address_type'], 'C')
    if g == 'B' and (d.get('address') or {}).get('mountain_yn') == 'Y':
        g = 'B산'
    return {'위도': float(d['y']), '경도': float(d['x']), '좌표정확도': g, '카카오주소': d['address_name'],
            '카카오주소종류': d['address_type'], '좌표출처': 'kakao_addr', '조회주소': q,
            '카카오법정동코드': (d.get('address') or {}).get('b_code', '')}


def by_place(name, sgg, near):
    cn = core(name)
    if len(cn) < 2 or not sgg:
        return None
    docs = kakao('keyword', f'{sgg} {cn}', size=5) or []
    for d in docs:
        addr = d.get('road_address_name') or d.get('address_name') or ''
        if sgg.split()[0] not in addr:
            continue
        sim = SequenceMatcher(None, cn, core(d['place_name'])).ratio()
        if sim < 0.5 and cn not in d['place_name']:
            continue
        pt = (float(d['y']), float(d['x']))
        if near and dist_m(pt, near) > 3000:
            continue
        return {'위도': pt[0], '경도': pt[1], '좌표정확도': 'P', '카카오주소': addr, '카카오주소종류': 'PLACE',
                '좌표출처': 'kakao_place', '조회주소': f'{sgg} {cn}', '카카오장소ID': d['id'],
                '카카오장소명': d['place_name'], '이름유사도': round(sim, 2)}
    return None


MT_NEAR, MT_FAR = 300, 1000             # 산지 교차 확인: 이 안이면 장소 좌표로 교체, 이보다 멀면 필지가 넓다는 신호


def check_mountain(r, best):
    """임야 필지는 넓어서 중심점이 실제 화장실과 멀 수 있다 → 화장실명 장소검색으로 교차 확인
    산지확인: 장소로 교체(300m 안) / 중간(300m~1km) / 멀리 떨어짐(1km 넘음, 숨김 후보) / 장소 없음"""
    sgg = ' '.join(x for x in (r['코드시도'], r['코드시군구']) if x)
    place = by_place(r['화장실명'], sgg, None)
    if not place:
        return {**best, '산지확인': '장소 없음'}
    d = dist_m((best['위도'], best['경도']), (place['위도'], place['경도']))
    if d <= MT_NEAR and region_ok(r, place):
        return {**place, '좌표정확도': 'B산', '산지확인': '장소로 교체', '산지거리m': round(d),
                '좌표비고': f'임야 필지 {best["카카오주소"]} → 같은 이름 장소({round(d)}m)'}
    return {**best, '산지확인': '중간' if d <= MT_FAR else '멀리 떨어짐', '산지거리m': round(d),
            '카카오장소명': place['카카오장소명'], '카카오장소ID': place['카카오장소ID'],
            '장소위도': place['위도'], '장소경도': place['경도']}      # 앱에서 핀을 장소(입구·주차장 쪽) 좌표로 옮길 수 있게


SIDO_SHORT = {'경상남도': '경남', '경상북도': '경북', '충청남도': '충남', '충청북도': '충북', '경기도': '경기',
              '전라남도': '전남', '전라북도': '전북', '강원도': '강원', '서울특별시': '서울', '부산광역시': '부산',
              '대구광역시': '대구', '인천광역시': '인천', '광주광역시': '광주', '대전광역시': '대전', '울산광역시': '울산'}
# 행정구역 이름 → 시군구코드 — **공통지식 기준자료를 불러 쓴다**(고치지 않는다).
# 이름으로 비교하면 개편 뒤 맞는 결과를 버리고(서구 != 서해구), 코드 하나끼리 비교해도 안 맞는다
# (옛 서구 28245 → 서해구 28275 + 검단구 28290). codes_of는 **옛 이름을 새 코드 묶음으로** 바꿔 준다.
_regions = None


def regions():
    '''공통지식 기준자료/행정구역/regions.py — 없으면 None(그러면 시군구를 묻지 않는다)'''
    global _regions
    if _regions is None:
        import importlib.util
        p = ROOT.parent / '공통지식' / '기준자료' / '행정구역' / 'regions.py'
        if not p.exists():
            _regions = False
        else:
            spec = importlib.util.spec_from_file_location('regions', p)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            _regions = m
    return _regions or None


def sgg_codes_of(expr, hint=''):
    ''''서구' + '인천광역시' → {'28275','28290'} · 못 바꾸면 빈 집합(그러면 묻지 않는다)'''
    R = regions()
    if not R or not str(expr).strip():
        return set()
    try:
        return set(R.codes_of(expr, hint)['시군구'])
    except Exception:
        return set()


# 자치단체코드(7) → 시군구코드(5). 시군구를 **이름으로** 비교하면 행정구역 개편 뒤 맞는 결과를 버린다
# (서구 ≠ 서해구, 중구 ≠ 제물포구) → 코드로 대조한다(착한가격 세션 #60이 알려 준 꼴, 2026-12-11).
_sgg_code = {}


def set_sgg_codes(path=None):
    p = Path(path) if path else (ROOT / 'data' / 'sgg_codes.json')
    if p.exists():
        _sgg_code.update(json.loads(p.read_text(encoding='utf-8')))
    return len(_sgg_code)


# 아는 시도 이름(긴꼴·짧은꼴). 비어 있으면 '이미 시도로 시작하는 주소'를 못 알아보고 자치단체를 덧붙이게 되므로
# 기본값을 깔아 두고, 자료에 새 시도명이 있으면 set_sido_keys로 더한다(지우지 않는다).
_sido_keys = set(SIDO_SHORT) | set(SIDO_SHORT.values()) | {
    '강원특별자치도', '전북특별자치도', '제주특별자치도', '세종특별자치시', '세종'}


def sido_key(s):
    s = str(s).strip()
    return SIDO_SHORT.get(s, s)


def set_sido_keys(vals):
    """자료에 나온 시도 이름을 사전에 더한다 — 새 시도명이 생겨도 코드를 안 고치게"""
    for v in vals:
        v = str(v).strip()
        if v:
            _sido_keys.update({v, sido_key(v)})


def queries(r, q):
    """맨 주소는 전국에서 같은 도로명을 찾아 다른 도시에 꽂힌다(T38: '중앙로 358' → 광주가 아니라 동두천).
    시도로 시작하지 않는 주소에는 자치단체를 앞에 붙여 묻는다 — 시도+시군구 먼저, 안 되면 시도만."""
    if not q:
        return []
    head = q.split()[0]
    if head in _sido_keys or sido_key(head) in _sido_keys:
        return [q]
    sido, sgg = str(r.get('코드시도', '')).strip(), str(r.get('코드시군구', '')).strip()
    if not sido or sido in q or sido_key(sido) in q:
        return [q]                           # 자치단체를 모르거나 이미 적혀 있으면 손대지 않는다(두 번 붙지 않게)
    w = q.split()
    if len(w) >= 2 and re.search(r'[시군구]$', w[1]):
        # 첫 낱말이 아는 시도가 아닌데 **둘째 낱말이 시군구**다 → 첫 낱말이 깨진 시도다
        # ('서을특별시 광진구 …', '경상님도 양산시 …', '경기도수원시 영통구 …'). 바꿔 끼워 먼저 묻는다.
        # 원본 오타는 지역을 앞에 붙여도 남아 있어 못 찾는다(착한가격 #60, 2026-12-11).
        return list(dict.fromkeys([f'{sido} ' + ' '.join(w[1:]), f'{sido} {q}']))
    if re.search(r'[시군구]$', head):          # '함평군 ○○로 1' — 시군구는 이미 있다
        return [f'{sido} {q}']
    out = [f'{sido} {sgg} {q}'.replace('  ', ' ').strip(), f'{sido} {q}']
    return list(dict.fromkeys(out))


def _we_added_region(r, res):
    """우리가 자치단체를 붙여 물은 주소인가 — 원본에는 지역이 적혀 있지 않았다.
    원본이 적은 주소는 경계·관리 지자체 차이로 시군구가 어긋나는 것이 정상인 행이 있어(28곳) 손대지 않는다."""
    sido = str(r.get('코드시도', '')).strip()
    if not sido or sido not in str(res.get('조회주소', '')):
        return False
    src = str(r.get('소재지도로명주소', '')) + str(r.get('소재지지번주소', ''))
    return sido not in src and sido_key(sido) not in src


def region_ok(r, res):
    """찾은 좌표가 배정된 자치단체 밖이면 믿지 않는다 — 원본 주소에 시도가 적혀 있을 때는 주소를 따른다.
    시도는 늘 본다. **시군구는** 우리가 지역을 붙여 물은 결과와 장소검색(P) 결과에만 요구한다 —
    그 둘은 「전국에서 이름으로 찾은 것」이라 다른 구에 꽂혀도 아무 표시가 남지 않는다(T38 남은 빈틈, 2026-12-11)."""
    ka = str(res.get('카카오주소', '')).split()
    if not ka:
        return False                         # 확인할 주소가 없으면 믿지 않는다(표본 11번) — 틀린 핀보다 없는 핀
    want = sido_key(r.get('코드시도', ''))
    if not want:
        return True
    asked = str(res.get('조회주소', '')).split()
    if asked and (asked[0] in _sido_keys or sido_key(asked[0]) in _sido_keys) and sido_key(asked[0]) != want:
        return True                          # 원본이 다른 시도 주소를 적었다(김포공항역=서울) → 주소가 우선
    if sido_key(ka[0]) != want:
        return False
    if _we_added_region(r, res) or str(res.get('좌표출처', '')) == 'kakao_place':
        mine = sgg_codes_of(r.get('코드시군구', ''), r.get('코드시도', ''))
        if not mine:
            return True                      # 배정 시군구를 코드로 못 바꿨다 → 물을 수 없다(세종은 시군구 칸이 비어 있다)
        b = str(res.get('카카오법정동코드', ''))[:5]
        if b:
            return b in mine                 # 법정동코드가 있으면 그것으로(주소검색)
        got = sgg_codes_of(res.get('카카오주소', ''))
        if not got:
            return True                      # 결과를 코드로 못 바꿨다 → 묻지 않는다
        return bool(mine & got)              # 겹치면 같은 곳 (옛 서구 → 서해구 · 옛 동구 → 제물포구)
    return True

def locate(r):
    cands = []
    if r['검증결과'] == '정상' and r['정규주소']:
        cands.append(r['정규주소'])
    cands += [clean(r['소재지도로명주소']), clean(r['소재지지번주소'])]
    best = None
    tried = [v for c in cands if c for v in queries(r, c)]
    for q in dict.fromkeys(tried):
        res = by_address(q)
        if res and not region_ok(r, res):
            res = None                       # 다른 자치단체에 꽂힌 결과는 버린다(T38)
        if res and (best is None or ORDER[res['좌표정확도']] < ORDER[best['좌표정확도']]):
            best = res
        if best and best['좌표정확도'] == 'A':
            break
    if best is None or best['좌표정확도'] == 'C':
        sgg = ' '.join(x for x in (r['코드시도'], r['코드시군구']) if x)
        near = (best['위도'], best['경도']) if best else None
        place = by_place(r['화장실명'], sgg, near)
        if place and not region_ok(r, place):
            place = None                     # 장소검색도 자치단체 밖이면 버린다(T38)
        if place:
            place['좌표비고'] = f'주소 결과 {best["카카오주소"]}(대략)' if best else '주소 검색 실패'
            best = place
    if best and best['좌표정확도'] == 'B산':
        best = check_mountain(r, best)
    if best is None:                     # 필지가 나뉘거나 합쳐져 번지가 없을 때: 본번 → 동·리 (둘 다 대략)
        lot = clean(r['소재지지번주소'])
        for q, note in ((re.sub(r'(\d+)-\d+\s*$', r'\1', lot), '본번 필지로 찾음'),
                        (re.sub(r'\s*(산\s*)?\d+(-\d+)?\s*$', '', lot), '동·리 중심')):
            for qq in (queries(r, q) if q != lot else []):
                res = by_address(qq)
                if res and region_ok(r, res):
                    return {**res, '좌표정확도': 'C', '좌표비고': note}
    return best or {'좌표정확도': 'X', '좌표출처': '', '좌표비고': '주소·장소 검색 실패'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    df = pd.read_csv(P / 'toilets_addr.csv', dtype=str, encoding='utf-8-sig').fillna('')
    if a.limit:
        df = df.head(a.limit)
    rows = df.to_dict('records')
    set_sido_keys(df['코드시도'].unique())
    set_sgg_codes()
    print(f'{len(rows):,}곳 좌표 변환', flush=True)
    out, done = [], 0
    with ThreadPoolExecutor(WORKERS) as ex:
        for r, g in zip(rows, ex.map(locate, rows)):
            out.append({**r, **g})
            done += 1
            if done % 2000 == 0:
                save_cache()
                print(f'  {done:,}/{len(rows):,}', flush=True)
    save_cache()
    cols = ['위도', '경도', '좌표정확도', '좌표출처', '카카오주소', '카카오주소종류', '카카오법정동코드', '조회주소', '카카오장소ID', '카카오장소명', '이름유사도', '산지확인', '산지거리m', '장소위도', '장소경도', '좌표비고']
    geo = pd.DataFrame(out).reindex(columns=list(df.columns) + [c for c in cols if c not in df.columns])
    geo.to_csv(P / 'toilets_geo.csv', index=False, encoding='utf-8-sig')

    kind = (geo['소재지도로명주소'].str.strip() != '').map({True: '도로명 있음', False: '지번만'})
    print('\n좌표 정확도 × 원본 주소 종류')
    print(pd.crosstab(geo['좌표정확도'], kind, margins=True))
    print('\n좌표 정확도 × 구분')
    print(pd.crosstab(geo['좌표정확도'], geo['구분명'], margins=True))
    print('\n산지(B산) 교차 확인', geo.loc[geo['좌표정확도'] == 'B산', '산지확인'].value_counts().to_dict())
    disp = geo['좌표정확도'].isin(['A', 'B', 'B산', 'P'])
    off = geo[disp].apply(lambda r: not region_ok(r, r), axis=1)
    print(f'\n배정 시도 밖에 꽂힌 표시 등급 핀 {int(off.sum()):,}곳(T38 회귀 감시)')
    if int(off.sum()):
        print(geo[disp][off][['관리번호', '화장실명', '코드시도', '조회주소', '카카오주소', '좌표정확도']].head(20).to_string(index=False))
    ok = geo[geo['좌표정확도'] != 'X']
    same = ok.groupby([ok['위도'].astype(float).round(5), ok['경도'].astype(float).round(5)]).size()
    print(f'\n같은 좌표에 2곳 이상: 좌표 {int((same > 1).sum()):,}개, 화장실 {int(same[same > 1].sum()):,}곳')
    print('저장: data/processed/toilets_geo.csv')


if __name__ == '__main__':
    main()
