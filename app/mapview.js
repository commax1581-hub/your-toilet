/* 지도로 보기 — 목록과 같은 결과를 지도에 놓는다.
   핀은 구분(공중·개방)으로 색을, 같은 자리는 숫자를, 닫힌 곳은 흐리게. 아래 카드와 핀이 서로 연동된다.
   지도를 옮기면 "이 지역에서 다시 찾기"가 뜬다(마음대로 다시 찾지 않는다 — 사용자가 누를 때만). */
'use strict';

/* 핀과 아래 카드는 **같은 배열 하나**(mapItems)를 본다.
   전에는 역 핀을 overlays 앞쪽에 따로 넣어 `selectCard(i)`가 엉뚱한 핀을 켰다(T26). */
let map2 = null, overlays = [], baseDot = null, cardIdx = 0, mapItems = [], ignoreMove = true;

function pinHtml(g, i, now) {
  const open = g.list.some((r) => ['open', 'soon'].includes(cardState(r, now).k));
  const k = KINDS[g.list[0].t] || KINDS[0];
  const label = g.list.length > 1 ? g.list.length : '';
  const name = g.list.length > 1 ? groupName(g.list) : g.list[0].n;   // 고른 핀에만 보이는 이름표
  const dist = g.m < 1000 ? `${Math.round(g.m)}m` : `${(g.m / 1000).toFixed(1)}km`;
  return `<div class="mpin ${k.c}${open ? '' : ' shut'}${i === cardIdx ? ' on' : ''}" data-i="${i}" role="button" tabindex="0" aria-label="${esc(name)} ${dist}${g.list.length > 1 ? ` · ${g.list.length}곳` : ''}">
      <svg><use href="#i-toilet"/></svg>${label ? `<b>${label}</b>` : ''}
      <span class="lab">${esc(name)}<small>${dist}</small></span></div>`;
}

/** 겹친 핀 — 그 자리의 화장실을 **모두** 보여 고르게 한다(과제 9).
    전에는 핀에 '3'이 떠도 카드를 누르면 **맨 앞 한 곳만** 열려, 나머지는 없는 것과 같았다. */
function openPick(g, mm, now) {
  const body = $('#pick-body');
  body.innerHTML = `<h2>이 자리에 ${g.list.length}곳</h2>
    <div class="picks">${g.list.map((r, j) => {
      const k = KINDS[r.t] || KINDS[0], st = statePill(r, now);
      return `<button class="srow" data-j="${j}"><svg class="sic"><use href="#i-toilet"/></svg>
        <div class="stx"><b>${esc(r.n)}</b><span>${k.l} · ${esc(shortAddr(r.a))}</span></div>${st.html}</button>`;
    }).join('')}</div>
    <button class="btn main" data-close>닫기</button>`;
  body.querySelectorAll('[data-j]').forEach((b) => (b.onclick = () => {
    $('#s-pick').classList.remove('on');
    openDetail(g.list[+b.dataset.j], mm);
  }));
  const shut = () => $('#s-pick').classList.remove('on');
  body.querySelectorAll('[data-close]').forEach((b) => (b.onclick = shut));
  $('#s-pick').querySelector('.dim').onclick = shut;
  $('#s-pick').classList.add('on');
}

/** 지도 화면 열기 — 목록이 만든 묶음(S.groups)을 그대로 쓴다 */
async function openMap() {
  go('map');
  try {
    await kakaoReady();
  } catch (e) {
    $('#mapcards').innerHTML = '<div class="mcard"><b>지도를 불러오지 못했어요</b><span>목록으로 보실 수 있어요.</span></div>';
    return;
  }
  const now = new Date(), base = S.base;
  // 지자체 묶음과 역을 **거리순 한 줄**로 세운다(목록과 같은 차례)
  mapItems = (S.groups || []).map((g) => ({ t: 'g', m: g.m, g }))
    .concat((S.rails || []).map((x) => ({ t: 'r', m: x.m, st: x.st })))
    .sort((a, b) => a.m - b.m);
  cardIdx = 0;
  const center = new kakao.maps.LatLng(base.la, base.lo);
  if (!map2) {
    map2 = new kakao.maps.Map($('#map2'), { center, level: 4 });
    // 우리가 지도를 움직인 것(처음 맞추기·카드 넘김)과 사용자가 움직인 것을 가른다
    const moved = () => { if (!ignoreMove) $('#b-again').hidden = false; };
    kakao.maps.event.addListener(map2, 'dragend', moved);
    kakao.maps.event.addListener(map2, 'zoom_changed', moved);
  } else {
    map2.relayout();
    map2.setCenter(center);
  }
  $('#map-s').textContent = `${hhmm(now)} 기준 · ${mapItems.length}곳${S.openOnly ? ' · 지금 열림만' : ''}${filterOn() ? ' · 거르는 중' : ''}`;
  $('#b-again').hidden = true;
  /* 거르기 단추 — ‘지금 열린 곳만’을 **켜고 끄는** 한 가지 단추다(과제 10).
     전에는 「지금 열림만 · 모두 보기」처럼 **두 상태를 한 줄에 적어**, 지금이 어느 쪽인지
     읽어낼 수 없었다. 이제 글자는 **한 가지**고, 켜진 표는 ✓와 색으로 보인다.
     다른 거르기가 켜져 있다는 것은 위 줄(`#map-s`)에 「거르는 중」으로 나온다. */
  const mf = $('#b-mfilter');
  mf.hidden = false;
  mf.classList.toggle('on', S.openOnly);
  mf.setAttribute('aria-pressed', S.openOnly ? 'true' : 'false');
  mf.textContent = S.openOnly ? '지금 열린 곳만 ✓' : '지금 열린 곳만';
  mf.onclick = async () => { S.openOnly = !S.openOnly; await showList(true); openMap(); };

  overlays.forEach((o) => o.setMap(null));
  overlays = [];
  if (baseDot) baseDot.setMap(null);
  baseDot = new kakao.maps.Circle({ center, radius: 6, strokeWeight: 3, strokeColor: '#fff', fillColor: '#2563eb', fillOpacity: 1 });
  baseDot.setMap(map2);

  mapItems.forEach((it, i) => {
    const el = document.createElement('div');
    if (it.t === 'r') {
      // 역은 핀 모양·색을 달리해 **출처가 다르다는 것**을 지도에서도 알 수 있게 한다(6-27)
      el.innerHTML = `<div class="mpin rail${i === cardIdx ? ' on' : ''}" data-i="${i}" role="button" tabindex="0" aria-label="${esc(it.st.n)}역"><svg><use href="#i-train"/></svg>
          <span class="lab">${esc(it.st.n)}역<small>${it.m < 1000 ? `${Math.round(it.m)}m` : `${(it.m / 1000).toFixed(1)}km`}</small></span></div>`;
    } else {
      el.innerHTML = pinHtml(it.g, i, now);
    }
    el.firstElementChild.onclick = () => selectCard(i, true);
    const pos = it.t === 'r' ? new kakao.maps.LatLng(it.st.la, it.st.lo)
      : new kakao.maps.LatLng(it.g.list[0].la, it.g.list[0].lo);
    const ov = new kakao.maps.CustomOverlay({ position: pos, content: el, yAnchor: 1, clickable: true });
    ov.setMap(map2);
    // 처음 고른 핀도 맨 위로 — 이것을 selectCard 에만 두어, 카드를 넘기기 전까지
    // **첫 이름표가 다른 핀에 가렸다**.
    if (ov.setZIndex) ov.setZIndex(i === cardIdx ? 10 : 0);
    overlays.push(ov);
  });

  /* 확대 수준은 **반경으로** 정한다. 모든 핀을 담는 자동 맞춤(setBounds)은 멀리 있는 한 곳 때문에
     지도가 너무 멀어져 핀이 작아지고(레벨 7), 그 뒤 억지로 당기면 핀이 화면 밖으로 밀려 사라졌다. */
  ignoreMove = true;
  map2.setCenter(center);
  map2.setLevel(S.radius <= 300 ? 3 : S.radius <= 500 ? 4 : S.radius <= 1000 ? 5 : S.radius <= 2000 ? 6 : 7);
  setTimeout(() => { ignoreMove = false; $('#b-again').hidden = true; }, 700);

  // 아래 카드 — 좌우로 넘기면 지도가 따라간다(역도 같은 줄에 선다)
  $('#mapcards').innerHTML = mapItems.map((it, i) => {
    // 거리보다 걷는 시간이 먼저다(과제 10·11) — 목록 카드와 같은 말로 적는다
    const dist = `걸어서 ${Math.max(1, Math.round(it.m / WALK))}분 · ${it.m < 1000 ? `${Math.round(it.m)}m` : `${(it.m / 1000).toFixed(1)}km`}`;
    if (it.t === 'r') {
      const st = it.st, s = railState(st, now), t0 = st.t[0] || {};
      return `<div class="mcard rail" data-i="${i}" role="button" tabindex="0">
          <div class="h"><b><span class="ln">${esc(lineLabel(st))}</span>${esc(st.n)}역</b><span class="d">${dist}</span></div>
          <div class="meta"><span class="badge"><svg class="ic"><use href="#i-train"/></svg>${esc(st.src)}</span>${s.html}</div>
          <div class="a">${esc(t0.f || '')}${t0.f ? ' · ' : ''}개찰구 ${t0.g ? '안' : '밖'}${t0.x ? ` · ${esc(t0.x)}번 출구` : ''}</div>
          <a class="mgo" href="${naverWalkUrl(st.la, st.lo, `${lineLabel(st)} ${st.n}역`)}" target="_blank" rel="noopener"><svg><use href="#i-walk"/></svg>길찾기</a>
        </div>`;
    }
    const g = it.g, r = g.list[0], k = KINDS[r.t] || KINDS[0], st = statePill(r, now);
    const name = g.list.length > 1 ? `${groupName(g.list)}` : r.n;
    return `<div class="mcard" data-i="${i}" role="button" tabindex="0">
        <div class="h"><b>${esc(name)}</b><span class="d">${dist}</span></div>
        <div class="meta"><span class="pill ${k.c}"><svg><use href="${k.i}"/></svg>${k.l}</span>${st.html}</div>
        <div class="a">${esc(shortAddr(r.a))}</div>
        <a class="mgo" href="${naverWalkUrl(r.la, r.lo, r.n)}" target="_blank" rel="noopener"><svg><use href="#i-walk"/></svg>길찾기</a>
      </div>`;
  }).join('');
  $('#mapcards').querySelectorAll('.mcard').forEach((c) => (c.onclick = (e) => {
    if (e.target.closest('.mgo')) return;                 // 길찾기 단추는 그대로 링크로 열린다
    const it = mapItems[+c.dataset.i];
    if (it.t === 'r') openRailDetail(it.st, it.m);
    else if (it.g.list.length > 1) openPick(it.g, it.m, new Date());   // 겹친 자리는 고르게 한다(과제 9)
    else openDetail(it.g.list[0], it.m);
  }));
  $('#mapcards').onscroll = () => {                       // 넘긴 카드에 맞춰 지도를 움직인다
    const box = $('#mapcards'), i = Math.round(box.scrollLeft / (box.firstElementChild.offsetWidth + 10));
    if (i !== cardIdx && mapItems[i]) selectCard(i, false);
  };
}

/** 카드·핀 고르기 — 핀에서 누르면 카드를 그리로, 카드를 넘기면 지도를 그리로 */
function selectCard(i, fromPin) {
  cardIdx = i;
  const it = mapItems[i];
  if (!it) return;
  overlays.forEach((o, j) => {
    const el = o.getContent().firstElementChild;
    if (el) el.classList.toggle('on', j === i);
    if (o.setZIndex) o.setZIndex(j === i ? 10 : 0);   // 오버레이는 제각각 따로 쌓인다 — 속에 준 z-index만으로는 이름표가 덮인다
  });
  if (fromPin) {
    const box = $('#mapcards');
    box.scrollTo({ left: i * (box.firstElementChild.offsetWidth + 10), behavior: 'smooth' });
  }
  ignoreMove = true;                                      // 카드를 넘겨서 움직인 것은 "지도를 옮겼다"가 아니다
  map2.panTo(it.t === 'r' ? new kakao.maps.LatLng(it.st.la, it.st.lo)
    : new kakao.maps.LatLng(it.g.list[0].la, it.g.list[0].lo));
  setTimeout(() => { ignoreMove = false; }, 600);
}

$('#b-map').onclick = () => openMap();
$('#b-list').onclick = () => go('list');
$('#b-recenter').onclick = () => {
  if (!map2) return;
  ignoreMove = true;
  map2.panTo(new kakao.maps.LatLng(S.base.la, S.base.lo));
  setTimeout(() => { ignoreMove = false; $('#b-again').hidden = true; }, 600);
};
$('#b-again').onclick = async () => {                      // 지도를 옮긴 자리에서 다시 찾기
  const c = map2.getCenter();
  S.query = null;
  S.base = { la: c.getLat(), lo: c.getLng(), addr: '지도에서 고른 자리', name: '' };
  $('#b-again').hidden = true;
  geocoder.coord2Address(c.getLng(), c.getLat(), (res, st) => {
    if (st === kakao.maps.services.Status.OK && res.length) {
      const r = res[0];
      S.base.addr = (r.road_address && r.road_address.address_name) || (r.address && r.address.address_name) || '이 위치';
      S.base.name = (r.road_address && r.road_address.building_name) || '';
    }
  });
  await showList(true);                                    // 목록을 다시 만들고(화면은 지도에 머문다)
  openMap();
};
