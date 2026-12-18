// 살까말까 - 화면 동작: 목록 불러오기, 검색·필터, 카드, 할인 기록 패널 (index.html 이 불러 쓴다)

const VERDICTS = [
  { code: "",        key: "all",     label: "전체" },
  { code: "buy",     key: "buy",     label: "지금 구매",     color: "var(--buy)" },
  { code: "wait",    key: "wait",    label: "세일 기다리기", color: "var(--wait)" },
  { code: "hold",    key: "hold",    label: "보류",          color: "var(--hold)" },
  { code: "unknown", key: "unknown", label: "가격 정보 없음", color: "var(--unknown)" },
];
const DEFAULTS = { q: "", genre: "", verdict: "", view: "", ko: "", adult: "", sort: "reviews" };

// 모아보기: 반응이 엇갈리는 게임 묶음. 고르면 그 묶음에 맞는 정렬(차이가 큰 순)로 바뀐다
// 기준 숫자는 서버(app.py)의 GAP_WARN, TREND_WARN 등을 /api/meta 로 받아 쓴다
const VIEWS = [
  { code: "ko_low",  label: "한국 평가가 더 낮음", sort: "gap",   bad: true,
    note: c => `한국어와 영어 리뷰가 각각 ${c.min_sample}개 이상인 게임 중, 한국어 리뷰의 긍정률이 영어보다 ${c.gap_warn}%p 이상 낮은 게임이에요. 해외 평점만 보고 사면 실망할 수 있어요.` },
  { code: "ko_high", label: "한국 평가가 더 높음", sort: "gap",
    note: c => `한국어와 영어 리뷰가 각각 ${c.min_sample}개 이상인 게임 중, 한국어 리뷰의 긍정률이 영어보다 ${c.gap_warn}%p 이상 높은 게임이에요. 해외 평점만 보면 지나치기 쉬워요.` },
  { code: "drop",    label: "최근 평가가 나빠짐", sort: "trend", bad: true,
    note: c => `최근 30일 리뷰가 ${c.trend_min}개 이상인 게임 중, 최근 30일 긍정률이 전체 기간보다 ${c.trend_warn}%p 이상 낮은 게임이에요. 업데이트, 가격, 운영 문제로 반응이 바뀌었을 수 있어요.` },
  { code: "rise",    label: "최근 평가가 좋아짐", sort: "trend",
    note: c => `최근 30일 리뷰가 ${c.trend_min}개 이상인 게임 중, 최근 30일 긍정률이 전체 기간보다 ${c.trend_warn}%p 이상 높은 게임이에요. 출시 때의 문제를 고쳐서 평가가 회복되고 있을 수 있어요.` },
  // 찜한 게임: 서버에 저장하지 않고 이 브라우저에 적어 둔 게임 번호만 보낸다. 정렬은 바꾸지 않는다
  { code: "wish",    label: "찜한 게임", sort: "", mine: true,
    note: () => "찜한 게임이 할인을 시작하거나 역대 최저가가 되면, 다음에 열 때 맨 위에 알려 드려요. 찜 목록은 로그인 없이 이 브라우저에만 저장돼요." },
];
// 모아보기 아이콘. 한국·영어 묶음은 카드의 반응 눈금과 같은 그림(작은 점 한국, 빈 원 영어),
// 최근 평가 묶음은 꺾이는 선이다. 카드의 '최근 30일' 줄에도 같은 선을 쓴다
const STEP = { drop: "M1.5 3.5h7l3 7h9", rise: "M1.5 10.5h7l3-7h9" };
const HEART = "M12 20.5 4.2 12.7A4.8 4.8 0 0 1 11 5.9l1 1 1-1a4.8 4.8 0 0 1 6.8 6.8z";   // 찜 버튼과 '찜한 게임' 아이콘
const GLYPH = {
  ko_low:  `<svg class="glyph" viewBox="0 0 26 14" aria-hidden="true"><path class="g-track" d="M1 7h24"/><path class="g-seg" d="M7 7h12"/><circle class="g-ko" cx="7" cy="7" r="3"/><circle class="g-en" cx="19" cy="7" r="4.3"/></svg>`,
  ko_high: `<svg class="glyph" viewBox="0 0 26 14" aria-hidden="true"><path class="g-track" d="M1 7h24"/><path class="g-seg" d="M7 7h12"/><circle class="g-en" cx="7" cy="7" r="4.3"/><circle class="g-ko" cx="19" cy="7" r="3"/></svg>`,
  drop:    `<svg class="glyph" viewBox="0 0 22 14" aria-hidden="true"><path class="g-step" d="${STEP.drop}"/></svg>`,
  rise:    `<svg class="glyph" viewBox="0 0 22 14" aria-hidden="true"><path class="g-step" d="${STEP.rise}"/></svg>`,
  wish:    `<svg class="glyph" viewBox="2 4 20 17.5" aria-hidden="true"><path class="g-heart" d="${HEART}"/></svg>`,
};
// 표본이 부족할 때 카드에 붙이는 짧은 설명 (자세한 이유는 라벨에 마우스를 올리면 나온다)
const SAMPLE_SHORT = { ko_low: "영어 리뷰로 판단", lang_low: "전체 언어 리뷰로 판단", low: "가격만 보고 판단" };

// 지금 걸려 있는 조건. 주소창의 ?q=…&genre=… 와 항상 같게 유지한다
const state = { ...DEFAULTS };
let page = 1;        // 지금까지 받은 페이지
let shown = 0;       // 화면에 그린 카드 수
let total = 0;       // 조건에 맞는 전체 게임 수
let requestNo = 0;   // 늦게 도착한 예전 응답을 버리기 위한 번호
let meta = { total: 0, genres: [], criteria: {}, views: {}, low_total: 0, price_newest: "", price_oldest: "", review_newest: "" };

// 찜 목록: { 게임번호: { at: 찜한 날, final, discount, verdict, low } }. 찜할 때의 가격과 판단을 같이 적어 두어,
// 나중에 할인이 시작되거나 역대 최저가가 되면 알려 줄 때 비교한다. 로그인 없이 이 브라우저(localStorage)에만 둔다
const WISH_KEY = "buyorwait.wish.v1";
let wish = {};
let lastViews = {};          // 마지막으로 받은 모아보기 숫자 (찜을 누르면 '찜한 게임' 숫자만 바로 고친다)
const itemsById = new Map(); // 화면에 그린 카드의 게임 데이터 (찜할 때 그때 가격을 적으려고)
function loadWish() {
  try { wish = JSON.parse(localStorage.getItem(WISH_KEY)) || {}; } catch { wish = {}; }
  if (typeof wish !== "object" || Array.isArray(wish)) wish = {};
}
function saveWish() {
  try { localStorage.setItem(WISH_KEY, JSON.stringify(wish)); } catch { /* 저장이 막힌 브라우저: 이번 방문 동안만 기억 */ }
}
const wishIds = () => Object.keys(wish).filter(id => /^\d+$/.test(id)).join(",");

const $ = id => document.getElementById(id);
const num = n => n.toLocaleString("ko-KR");
const won = n => num(n) + "원";
const pct = r => r.rate.toFixed(0) + "%";
const esc = s => String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const steamURL = g => `https://store.steampowered.com/app/${g.appid}/`;
const imageURL = g => g.header_image || `https://cdn.cloudflare.steamstatic.com/steam/apps/${g.appid}/header.jpg`;

// ── 주소창과 조건 맞추기 ───────────────────────
function readURL() {
  const p = new URLSearchParams(location.search);
  for (const k of Object.keys(DEFAULTS)) state[k] = p.get(k) ?? DEFAULTS[k];
}
function writeURL() {
  const p = new URLSearchParams();
  for (const k of Object.keys(DEFAULTS)) if (state[k] !== DEFAULTS[k]) p.set(k, state[k]);
  const qs = p.toString();
  history.replaceState(null, "", qs ? "?" + qs : location.pathname);
}
function syncInputs() {
  $("q").value = state.q;
  $("genre").value = state.genre;
  $("sort").value = state.sort;
  $("ko").checked = state.ko === "1";
  $("adult").checked = state.adult === "hide";
}

// ── 반응 눈금 ─────────────────────────────────
// 0~100% 줄 위에 한국(●), 영어(○) 긍정률을 찍고, 둘 사이를 선으로 잇는다.
// 한국어·영어 수치가 없는 게임은 전체 언어(◆) 하나만 찍는다.
function reactionHTML(g) {
  const ko = g.sample.code === "ok" ? g.reviews.koreana : null;
  const en = g.reviews.english && !["lang_low", "low"].includes(g.sample.code) ? g.reviews.english : null;
  const all = !ko && !en ? g.reviews.all : null;
  const marks = [], legend = [], spoken = [];
  let seg = "", delta = "";

  if (ko && en) {
    // 차이는 서버가 화면에 보이는 정수끼리 뺀 값(g.gap = 영어 - 한국)을 쓴다. 모아보기와 기준이 같아야 해서
    const diff = g.gap != null ? -g.gap : Math.round(ko.rate - en.rate);
    const bad = diff <= -meta.criteria.gap_warn;
    const lo = Math.min(ko.rate, en.rate), hi = Math.max(ko.rate, en.rate);
    seg = `<i class="seg ${bad ? "bad" : ""}" style="left:${lo}%;width:${hi - lo}%"></i>`;
    delta = `<span class="delta ${bad ? "bad" : ""}">${diff === 0 ? "한국과 영어권이 비슷함" : `한국이 ${Math.abs(diff)}%p ${diff < 0 ? "낮음" : "높음"}`}</span>`;
  }
  if (en)  { marks.push(`<i class="m en" style="left:${en.rate}%"></i>`);  legend.push(`<span class="k en">영어 <b>${pct(en)}</b></span>`);  spoken.push(`영어 ${pct(en)}`); }
  if (ko)  { marks.push(`<i class="m ko" style="left:${ko.rate}%"></i>`);  legend.unshift(`<span class="k ko">한국 <b>${pct(ko)}</b></span>`); spoken.unshift(`한국 ${pct(ko)}`); }
  if (all && all.rate != null) { marks.push(`<i class="m all" style="left:${all.rate}%"></i>`); legend.push(`<span class="k all">전체 언어 <b>${pct(all)}</b></span>`); spoken.push(`전체 언어 ${pct(all)}`); }

  return `<div class="gap" role="img" aria-label="긍정률 ${spoken.join(", ") || "정보 없음"}"><i class="mid"></i>${seg}${marks.join("")}</div>
          <p class="legend">${legend.join("")}${delta}</p>`;
}

// 최근 30일 반응이 전체 기간과 크게 다르면 눈금 아래에 한 줄 (서버가 표본 수와 날짜를 확인한 g.trend)
function trendHTML(g) {
  const t = g.trend, rec = g.reviews.recent;
  if (t == null || !rec || Math.abs(t) < meta.criteria.trend_warn) return "";
  const down = t < 0;
  return `<p class="trend ${down ? "down" : "up"}"><svg viewBox="0 0 22 14" aria-hidden="true"><path d="${STEP[down ? "drop" : "rise"]}"/></svg>
    <span>최근 30일 <b>${pct(rec)}</b>, 전체 기간보다 ${Math.abs(t)}%p ${down ? "낮음" : "높음"}</span></p>`;
}

// ── 설명 상자 ─────────────────────────────────
// 손잡이(버튼)에 커서를 올리면 title 과 text 가 든 상자가 뜬다.
// id 는 화면 읽기 프로그램이 손잡이와 설명을 이어 읽는 데 쓴다.
function hintHTML(id, cls, handle, title, text) {
  return `<span class="hint ${cls}">${handle.replace("<button", `<button type="button" aria-describedby="${id}"`)}`
       + `<span class="tip" role="tooltip" id="${id}"><b>${esc(title)}</b>${esc(text)}</span></span>`;
}
const PACKAGE_NOTE = "단품으로 팔지 않는 게임이라 가장 싼 패키지의 가격을 보여줘요. 본편 가격과 다를 수 있어요.";
const ADULT_NOTE = "스팀 사용자 태그에 '헨타이'가 있거나, '선정적 콘텐츠'와 '노출'이 함께 있는 게임이에요.";

// "2026-12-16" → "2026.12.16 출시", 아직 안 나온 게임은 "2027.04.29 출시 예정"
const TODAY = (() => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; })();
function releaseText(g) {
  if (g.release) return g.release.replace(/-/g, ".") + (g.release > TODAY ? " 출시 예정" : " 출시");
  return /출시 예정|곧 출시/.test(g.release_date || "") ? "출시 예정" : "";
}

// ── 카드 ──────────────────────────────────────
const LOW_SOURCE = "IsThereAnyDeal의 한국 스팀 가격 기록";

// 지금 가격이 역대 최저가인지 (서버 판단 price_call 과 같은 기준: 할인 중이고 기록 이하)
function atLow(g) {
  const low = g.low;
  return !!low && g.price_available && g.discount > 0 && g.final_price <= low.price;
}

function priceHTML(g) {
  if (!g.price_available) return `<span class="none">스팀 가격 정보 없음</span>`;
  const lowest = atLow(g) ? `<span class="lowest" title="${LOW_SOURCE} 기준">역대 최저가</span>` : "";
  if (g.discount > 0) {
    return `<strong>${won(g.final_price)}</strong><span class="off">-${g.discount}%</span>${lowest}<s>${won(g.initial_price)}</s>`;
  }
  return `<strong>${won(g.final_price)}</strong>${lowest}`;
}

// 가격 아래 한 줄: 역대 최저가. 지금이 역대 최저가이거나, 할인한 적이 없거나,
// 지금 가격이 기록보다 싸면(정가가 바뀌었거나 다른 상품의 기록일 수 있음) 생략
function lowLineHTML(g) {
  const low = g.low;
  if (!low || !low.cut || !g.price_available || atLow(g) || g.final_price < low.price) return "";
  const when = low.at ? `, ${low.at.slice(0, 4)}년 ${+low.at.slice(5, 7)}월` : "";
  return `<p class="lowline" title="${LOW_SOURCE}">역대 최저 <b>${won(low.price)}</b> (-${low.cut}%)${when}</p>`;
}

function wishButtonHTML(g) {
  const on = !!wish[g.appid];
  return `<button type="button" class="wish" aria-pressed="${on}" aria-label="${esc(g.name)} 찜하기" title="${on ? "찜 해제" : "찜하기"}">
    <svg viewBox="2 4 20 17.5" aria-hidden="true"><path d="${HEART}"/></svg></button>`;
}

function cardHTML(g) {
  const v = g.verdict, s = g.sample;
  const ko = g.reviews.koreana, en = g.reviews.english, all = g.reviews.all;
  const counts = s.code === "ok" || s.code === "ko_low"
    ? [ko && `한국어 ${num(ko.total)}개`, en && `영어 ${num(en.total)}개`].filter(Boolean).join(", ")
    : all ? `전체 ${num(all.total)}개` : "";
  const genres = g.genres.slice(0, 3).map(x => x.name).join(", ");
  const rel = releaseText(g);
  const sample = s.code === "ok" ? ""
    : hintHTML(`tip-s-${g.appid}`, "", `<button class="chip">${esc(s.label)}</button>`, s.label, s.note) + SAMPLE_SHORT[s.code] + (counts ? ", " : "");
  const ribbon = g.price_source === "package"
    ? hintHTML(`tip-p-${g.appid}`, "corner", `<button><span class="band">패키지</span></button>`, "패키지 가격", PACKAGE_NOTE) : "";
  return `<article class="card v-${v.code}" data-appid="${g.appid}">
    <a class="thumb" href="${steamURL(g)}" target="_blank" rel="noopener" tabindex="-1" aria-hidden="true">
      <img src="${esc(imageURL(g))}" alt="" loading="lazy" onerror="this.remove()">
      ${g.adult ? `<span class="adult" title="${esc(ADULT_NOTE)}">성인</span>` : ""}
      ${g.korean_support ? "" : `<span class="nokr">한국어 미지원</span>`}
    </a>
    <span class="tag">${esc(v.label)}</span>
    ${ribbon}
    <div class="body">
      <div class="title-row">
        <h2><a href="${steamURL(g)}" target="_blank" rel="noopener" title="스팀 상점에서 보기">${esc(g.name)}</a>${g.adult ? `<span class="sr">, 성인 게임</span>` : ""}</h2>
        ${g.metacritic != null ? `<span class="mc" title="메타크리틱 점수">${g.metacritic}</span>` : ""}
        ${wishButtonHTML(g)}
      </div>
      ${genres || rel ? `<p class="genres"><span>${esc(genres)}</span>${rel ? `<span class="rel">${rel}</span>` : ""}</p>` : ""}
      <div class="price">${priceHTML(g)}</div>
      ${lowLineHTML(g)}
      <p class="reason">${esc(v.reason)}</p>
      <div class="react">
        ${reactionHTML(g)}
        ${trendHTML(g)}
        ${g.ko_topic ? `<p class="why" title="불만 중 비중: 한국어 부정 리뷰 ${g.ko_topic.ko}%, 영어 ${g.ko_topic.en}% (다른 게임은 보통 차이 ${g.ko_topic.base}%p)">한국에서 특히 많은 불만 <b>${esc(g.ko_topic.label)}</b></p>` : ""}
        <p class="count">${sample}${counts ? "리뷰 " + counts : ""}</p>
      </div>
      ${histButtonHTML(g.appid)}
    </div>
  </article>`;
}

// ── 화면 그리기 ────────────────────────────────
function renderFound() {
  const g = meta.highlight;
  if (!g) return;
  const ko = g.reviews.koreana, en = g.reviews.english;
  $("found").innerHTML = `
    <img src="${esc(imageURL(g))}" alt="" onerror="this.remove()">
    <p class="found-say">영어 리뷰는 <b>${pct(en)}</b>가 추천했는데, 한국어 리뷰는 <b>${pct(ko)}</b>만 추천했어요.</p>
    <div>${reactionHTML(g)}</div>
    <p class="found-name"><button type="button" id="found-go">${esc(g.name)}</button> 해외 평점만 보면 놓치는 차이를 같이 보여줘요.</p>
    ${meta.views.ko_low > 1 ? `<button type="button" class="found-all" id="found-all">${GLYPH.ko_low}이렇게 한국 평가가 더 낮은 게임 ${num(meta.views.ko_low)}개 보기</button>` : ""}`;
  $("found").hidden = false;
  $("found-go").addEventListener("click", () => {
    Object.assign(state, DEFAULTS, { q: g.name });
    syncInputs();
    reload();
    $("q").scrollIntoView({ block: "center" });
  });
  $("found-all")?.addEventListener("click", () => {
    Object.assign(state, DEFAULTS, { view: "ko_low", sort: "gap" });
    syncInputs();
    reload();
    $("views").scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  });
}

// 모아보기 '한국 평가가 더 낮음'의 공통 원인: 한국어 부정 리뷰가 영어보다 많이 말한 불만 (평균 차이 3%p 이상, 많은 순 3개)
// '한국 평가가 더 낮음' 묶음 설명 뒤에 붙는 한 줄: 이 게임들의 불만 종류가 다른 게임과 다른가
function topicSummaryText() {
  const s = meta.topic_summary;
  if (!s || !s.top) return "";
  const gap = Math.abs(s.top.gap);
  if (gap < 3) {
    return ` 부정 리뷰의 불만 종류는 다른 게임 ${num(s.others)}개와 거의 같아서(가장 큰 차이 ${gap.toFixed(0)}%p),`
         + ` 다른 걸 싫어하기보다 같은 문제를 더 엄하게 보는 쪽에 가까워요.`;
  }
  return ` 부정 리뷰의 불만 중 ${s.top.label} 비중이 다른 게임 ${num(s.others)}개보다 ${gap.toFixed(0)}%p ${s.top.gap > 0 ? "높았어요" : "낮았어요"}.`;
}

function renderViews(counts) {
  lastViews = counts;
  $("views").innerHTML = VIEWS.map(v => {
    const n = counts[v.code] || 0, on = state.view === v.code;
    const off = n === 0 && !on && !v.mine;
    return `<button type="button" data-view="${v.code}" class="${v.bad ? "bad" : v.mine ? "mine" : ""}" aria-pressed="${on}" ${off ? "disabled" : ""}>
        ${GLYPH[v.code]}${v.label}<span class="n">${num(n)}</span>
      </button>`;
  }).join("");
  // 고른 묶음의 기준을 버튼 바로 아래에 풀어 쓴다
  const v = VIEWS.find(x => x.code === state.view);
  $("viewnote").hidden = !v;
  if (!v) return;
  $("viewnote").className = "viewnote" + (v.bad ? " bad" : "");
  $("viewnote").textContent = v.note(meta.criteria) + (v.code === "ko_low" ? topicSummaryText() : "");
  // 휴대폰에서는 버튼 줄을 옆으로 밀어서 보므로, 고른 버튼이 가려져 있으면 보이게 옮긴다
  const box = $("views"), on = box.querySelector('[aria-pressed="true"]');
  if (!on) return;
  const br = box.getBoundingClientRect(), r = on.getBoundingClientRect();
  if (r.left < br.left || r.right > br.right) box.scrollLeft += r.left - br.left - 16;
}

function renderFilters(counts) {
  $("filters").innerHTML = VERDICTS
    .filter(v => v.key !== "unknown" || counts.unknown > 0)
    .map(v => `<button type="button" data-code="${v.code}" aria-pressed="${v.code === state.verdict}"
                 ${counts[v.key] === 0 && v.code !== state.verdict ? "disabled" : ""} style="--c:${v.color || "var(--ink)"}">
        ${v.color ? '<span class="dot"></span>' : ""}${v.label}<span class="n">${num(counts[v.key])}</span>
      </button>`).join("");
}

function renderStatus() {
  const filtered = Object.keys(DEFAULTS).some(k => k !== "sort" && state[k] !== DEFAULTS[k]);
  const genre = meta.genres.find(x => String(x.id) === state.genre);
  const view = VIEWS.find(x => x.code === state.view);
  const parts = [];
  if (view) parts.push(`'${view.label}'`);
  if (state.q) parts.push(`"${esc(state.q)}" 검색`);
  if (genre) parts.push(`${esc(genre.name)} 장르`);
  if (state.ko === "1") parts.push("한국어 리뷰로 판단");
  if (state.adult === "hide") parts.push("성인 게임 제외");
  $("status").innerHTML = `<span>${parts.length ? parts.join(", ") + " 결과 " : "전체 "}<strong>${num(total)}</strong>개</span>`
    + (filtered ? `<button type="button" class="linkbtn" id="reset">조건 지우기</button>` : "")
    + (meta.price_newest ? `<span class="asof">가격 기준 ${meta.price_newest.slice(5, 16).replace("-", "월 ").replace("T", "일 ")}</span>` : "");
}

function renderMore() {
  const left = total - shown;
  $("more").innerHTML = left > 0
    ? `<p>${num(total)}개 중 ${num(shown)}개를 보고 있어요</p>
       <button type="button" class="more">${Math.min(60, left)}개 더 보기</button>`
    : "";
}

function renderFooter() {
  const c = meta.criteria;
  const day = t => t ? t.replace("T", " ").slice(0, 16) : "-";
  // 가격을 확인한 날이 게임마다 다르면(새로고침을 안 했으면) 가장 오래된 날짜도 같이 알려줌
  const mixed = meta.price_oldest.slice(0, 10) !== meta.price_newest.slice(0, 10);
  $("footer").innerHTML = `
    <p>가격은 ${day(meta.price_newest)}에 스팀에서 확인했어요.${mixed ? ` 일부 게임은 ${meta.price_oldest.slice(0, 10)}에 확인한 가격이라 지금 할인과 다를 수 있어요.` : ""}
       리뷰는 ${day(meta.review_newest)}까지 가져왔어요.</p>
    <p>긍정률이 ${c.hold_rate}% 미만(스팀 등급 '복합적' 이하)이면 보류예요.
       ${meta.low_total
         ? `그 밖에는 할인 중이고 지금 가격이 한국 스팀 역대 최저가와 같거나 ${c.near_low}% 안쪽으로 비싸면(또는 할인율이 역대 최대면) 지금 구매, 아니면 세일 기다리기예요.
            역대 최저가는 ${LOW_SOURCE}이에요(${num(meta.low_total)}개 게임). 기록이 없는 게임은 할인율 ${c.buy_discount}% 이상이면 지금 구매예요.`
         : `그 밖에는 할인율 ${c.buy_discount}% 이상이면 지금 구매예요. 역대 최저가는 아직 판단에 반영하지 않았어요.`}
       한국 반응이 해외보다 ${c.gap_warn}%p 이상 낮으면 판단은 그대로 두고 주의 문구를 붙여요.
       한국어 리뷰가 ${c.min_sample}개 미만이거나 스팀이 언어별 수를 보여주지 않으면 영어, 그다음 전체 언어 리뷰로 판단해요. 카드 아래쪽을 누르면 그 게임의 할인 기록을 볼 수 있어요.
       모서리에 "패키지" 띠가 있는 게임은 단품으로 팔지 않아서 가장 싼 패키지의 가격을 보여줘요.
       "성인" 표시는 ${esc(ADULT_NOTE.replace("게임이에요.", "게임에 붙여요."))}</p>
    <p>모아보기의 '한국 평가가 더 낮음'과 '더 높음'은 한국어와 영어 리뷰가 각각 ${c.min_sample}개 이상인 게임 중 두 긍정률이 ${c.gap_warn}%p 이상 차이 나는 게임이에요.
       '최근 평가가 나빠짐'과 '좋아짐'은 최근 30일 리뷰가 ${c.trend_min}개 이상이고 그 수치를 ${c.trend_days}일 안에 확인한 게임 중, 최근 30일 긍정률이 전체 기간보다 ${c.trend_warn}%p 이상 차이 나는 게임이에요.
       최근 평가가 나빠진 게임도 판단은 그대로 두고 이유에 적어요. 최근 30일 리뷰는 모든 언어를 합친 수라서, 다른 나라에서만 생긴 문제로 떨어졌을 수도 있어요.</p>
    <p>눈금 읽는 법: 줄의 왼쪽 끝이 긍정률 0%, 오른쪽 끝이 100%예요. 검은 점은 한국어 리뷰, 빈 원은 영어 리뷰, 마름모는 전체 언어 리뷰예요.</p>
    <p>카드 제목 옆의 ♡를 누르면 모아보기 '찜한 게임'에 모여요. 찜한 게임이 할인을 시작하거나, 역대 최저가가 되거나, 판단이 바뀌면 다음에 열 때 맨 위에 알려 드려요.
      찜 목록은 로그인 없이 이 브라우저에만 저장돼요.</p>`;
}

function showError() {
  $("grid").innerHTML = `<div class="error">
    <strong>게임 데이터를 불러오지 못했어요.</strong>
    app.py가 실행 중인지, 같은 폴더에 salkka.db가 있는지 확인하세요.
  </div>`;
  $("more").innerHTML = "";
  if (!meta.total) $("status").textContent = "";   // 처음부터 못 불러왔으면 '불러오는 중' 문구를 지운다
}

// ── 할인 기록 패널 ─────────────────────────────
// 카드 아래쪽을 누르면, 그 카드가 있는 줄 바로 아래에 기록 패널을 끼워 넣는다.
let openId = null;          // 지금 펼쳐진 게임의 appid
let histNo = 0;             // 늦게 도착한 예전 응답을 버리기 위한 번호
let histData = null;        // 지금 패널에 그린 기록 (창 크기가 바뀌면 차트를 다시 그릴 때 씀)
const histCache = new Map();

const ICON_CLOSE = `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="m3.5 3.5 9 9m0-9-9 9"/></svg>`;

const parseT = t => new Date(t);
const sameYear = d => d.getFullYear() === new Date().getFullYear();
const fmtDay = (d, year) => `${year || !sameYear(d) ? d.getFullYear() + "년 " : ""}${d.getMonth() + 1}월 ${d.getDate()}일`;

function histButtonHTML(appid) {
  return `<button type="button" class="hist-btn" aria-expanded="false" aria-controls="history">
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1.5 13.5h13"/><path d="M2.5 11V8.5h3V6h3v3h3V4.5h2.5"/></svg>
    자세히 보기
    <svg class="chev" viewBox="0 0 12 8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m1.5 1.5 4.5 4.5 4.5-4.5"/></svg>
  </button>`;
}

// 우리 DB의 오늘 가격이 기록의 마지막 가격과 다르면, 기록 끝에 오늘 가격을 한 칸 붙인다.
// (그래야 한 줄 요약, 숫자 칸, 차트, 표가 모두 같은 가격을 말한다)
function withToday(d) {
  const last = d.points[d.points.length - 1], cur = d.current;
  if (cur && cur.t && cur.price > 0 && parseT(cur.t) > parseT(last.t) && (cur.price !== last.price || cur.cut !== last.cut)) {
    d.points = [...d.points, { t: cur.t, price: cur.price, regular: cur.regular, cut: cur.cut }];
    if (cur.cut > 0 && last.cut === 0) d.stats.sales += 1;     // 오늘 새로 시작된 할인
  }
  return d;
}

// 지금 가격을 기록과 비교한 한 문장
function headline(d) {
  const cur = d.current, low = d.stats.low, top = d.stats.max_cut;
  const lowDay = fmtDay(parseT(low.t));
  if (top.cut === 0) return "기록된 기간 동안 할인한 적이 없어요.";
  if (cur.cut > 0 && cur.price <= low.price) return `지금 <b>${won(cur.price)}</b>은 기록 중 가장 싼 가격이에요.`;
  if (cur.cut > 0) return `지금 ${cur.cut}% 할인 중이지만, 기록상 최저가 <b>${won(low.price)}</b>(${lowDay})보다 ${won(cur.price - low.price)} 비싸요.`;
  return `지금은 정가예요. 기록상 최저가는 <b>${won(low.price)}</b>(${lowDay}, -${low.cut}%)였어요.`;
}

function statsHTML(d) {
  const s = d.stats, first = parseT(d.points[0].t);
  const many = d.kind === "change" ? `가격이 바뀐 때 ${num(d.points.length)}번` : `가격을 확인한 날 ${num(d.points.length)}번`;
  return `<dl class="hist-stats">
    <div><dt>기록상 최저가</dt><dd class="v">${won(s.low.price)}</dd><dd class="sub">${fmtDay(parseT(s.low.t))}${s.low.cut ? `, -${s.low.cut}%` : ""}</dd></div>
    <div><dt>가장 큰 할인</dt><dd class="v">${s.max_cut.cut ? "-" + s.max_cut.cut + "%" : "없음"}</dd><dd class="sub">${s.max_cut.cut ? fmtDay(parseT(s.max_cut.t)) : "&nbsp;"}</dd></div>
    <div><dt>할인한 횟수</dt><dd class="v">${num(s.sales)}번</dd><dd class="sub">기록된 기간 기준</dd></div>
    <div><dt>기록 기간</dt><dd class="v">${fmtDay(first, true).replace(/ \d+일$/, "")}부터</dd><dd class="sub">${many}</dd></div>
  </dl>`;
}

function tableHTML(d) {
  const rows = [...d.points].reverse().map(p => `<tr><td>${fmtDay(parseT(p.t), true)}</td>
    <td class="n">${won(p.price)}</td><td class="n">${won(p.regular)}</td><td class="n">${p.cut ? "-" + p.cut + "%" : "정가"}</td></tr>`).join("");
  return `<details class="hist-table"><summary>표로 보기</summary><div class="scroll"><table>
    <thead><tr><th>${d.kind === "change" ? "바뀐 날" : "확인한 날"}</th><th class="n">판매가</th><th class="n">정가</th><th class="n">할인</th></tr></thead>
    <tbody>${rows}</tbody></table></div></details>`;
}

// 리뷰 반응 표: 한국어, 영어, 전체 언어, 최근 30일의 긍정 비율
const REVIEW_ROWS = [["koreana", "한국어"], ["english", "영어"], ["all", "전체 언어"], ["recent", "최근 30일"]];

function reviewSideHTML(d) {
  const rv = d.reviews || {}, basis = d.sample && d.sample.basis, min = meta.criteria.min_sample;
  // 최근 30일 반응이 전체보다 5%p 이상 다르면 따로 알려준다.
  // 서버가 최근 리뷰 수와 받은 날짜(오래되면 '최근'이 아님)를 확인한 값이라, 조건이 안 맞으면 null
  const trend = d.trend ?? 0;

  const rows = REVIEW_ROWS.map(([k, label]) => {
    const r = rv[k];
    // 최근 30일은 그 수치를 받은 날부터 거꾸로 30일이라 날짜를 같이 적는다
    const when = k === "recent" && d.recent_at ? `<span class="when">${fmtDay(parseT(d.recent_at))} 기준</span>` : "";
    const name = label + when + (k === basis ? `<span class="basis">판단 기준</span>` : "");
    if (!r || !r.total) {
      const why = k === "recent" ? "최근 30일 리뷰가 적어요" : "스팀이 따로 보여주지 않아요";
      return `<tr><th scope="row">${name}</th><td class="na">${why}</td></tr>`;
    }
    const low = r.total < min, down = k === "recent" && trend <= -5;
    return `<tr class="${low ? "low" : ""} ${down ? "down" : ""}"><th scope="row">${name}</th><td>
        <div class="rv-line"><span class="rbar" aria-hidden="true"><i style="width:${r.rate}%"></i></span><b>${r.rate.toFixed(0)}%</b></div>
        <div class="rv-n">긍정 ${num(r.positive)}, 부정 ${num(r.negative)}${low ? " (표본 부족)" : ""}</div>
      </td></tr>`;
  }).join("");

  const say = trend <= -5 ? `<p class="rv-say down">최근 30일 반응이 전체보다 <b>${-trend}%p 나빠졌어요.</b></p>`
            : trend >= 5 ? `<p class="rv-say">최근 30일 반응이 전체보다 <b>${trend}%p 좋아졌어요.</b></p>` : "";
  return `<aside class="hist-side" aria-labelledby="rv-title">
      <h4 id="rv-title">리뷰 반응</h4>
      <table class="rv-table"><caption class="sr">언어별 리뷰 긍정 비율</caption><tbody>${rows}</tbody></table>
      ${say}
      <p class="rv-foot">막대는 추천(긍정) 리뷰 비율이에요. 전체 언어와 최근 30일은 모든 언어의 리뷰를 합친 수예요. 줄마다 확인한 날이 달라서 개수가 조금 어긋날 수 있어요.</p>
    </aside>`;
}

function panelHTML(d) {
  const src = d.source === "itad"
    ? ` 출처 <a href="https://isthereanydeal.com/" target="_blank" rel="noopener">IsThereAnyDeal</a>`
    : "";
  return `<div class="hist-head">
      <div><h3 id="hist-title" tabindex="-1">${esc(d.name)}</h3><p class="hist-say">${headline(d)}</p></div>
      <button type="button" class="hist-close" aria-label="자세히 보기 닫기">${ICON_CLOSE}</button>
    </div>
    ${statsHTML(d)}
    <div class="hist-body">
      <div class="hist-main">
        <div class="chart" tabindex="0" role="group" aria-label="할인율 변화 차트. 왼쪽, 오른쪽 화살표로 기간을 옮겨 볼 수 있어요.">
          <div class="ch-svg"></div>
          <div class="ch-tip" hidden></div>
          <p class="sr" aria-live="polite"></p>
        </div>
        <div class="hist-foot"><p class="hist-note">${esc(d.note)}${src}</p>${tableHTML(d)}</div>
      </div>
      ${reviewSideHTML(d)}
    </div>
    ${topicsHTML(d)}`;
}

// ── 부정 리뷰가 말하는 불만 (crawl/review_topics.py) ─────
// 불만 종류마다 비중: 언어마다 불만이 나온 횟수 전체를 100으로 본 비율. 카드의 반응 눈금과 같은 그림(● 한국어, ○ 영어)이고,
// 한국어 쪽 비중이 영어보다 크게 높은 불만은 빨간 선으로 잇는다
function topicsHTML(d) {
  const t = d.topics;
  if (!t) return "";
  const both = t.rows.length > 0 && t.rows[0].en != null;
  const rows = t.rows.filter(r => r.ko >= 5 || (r.en ?? 0) >= 5).slice(0, 7);
  if (!rows.length) return "";
  const hot = new Set(t.hot.map(r => r.topic)), top = t.hot[0];
  // 언어마다 늘 나는 차이(예: 한국어 불만은 보통 번역 얘기가 더 많다)를 같이 적어야 '특히 많다'는 뜻이 맞는다
  const usual = b => Math.abs(b) < 1 ? "보통 비슷해요" : `보통 ${Math.abs(b)}%p ${b > 0 ? "많아요" : "적어요"}`;
  // 차이가 커 보여도 리뷰 수가 적어서 빨갛게 하지 않은 줄이 있으면, '없어요' 대신 그렇게 말한다
  const near = !top && both && rows.some(r => r.ko - r.en - (r.base || 0) >= meta.criteria.topic_hot);
  const say = top
    ? `한국어 부정 리뷰는 <b>${esc(top.label)}</b> 얘기가 영어보다 ${top.ko - top.en}%p 많아요 (다른 게임은 ${usual(top.base)}).`
    : !both ? ""
    : near ? "차이가 커 보이는 불만도 있지만, 리뷰 수로 보면 우연일 수 있는 정도예요."
    : "다른 게임과 견줘 한국에서 유독 많은 불만은 없어요.";
  const exTopic = top || rows[0], ex = t.examples[exTopic.topic];
  const items = rows.map(r => {
    const e = r.en ?? r.ko, lo = Math.min(r.ko, e), hi = Math.max(r.ko, e);
    return `<li class="${hot.has(r.topic) ? "hot" : ""}">
        <span class="tp-name">${esc(r.label)}</span>
        <span class="gap" aria-hidden="true"><i class="seg ${hot.has(r.topic) ? "bad" : ""}" style="left:${lo}%;width:${hi - lo}%"></i>${r.en != null ? `<i class="m en" style="left:${r.en}%"></i>` : ""}<i class="m ko" style="left:${r.ko}%"></i></span>
        <span class="tp-v"><b>${r.ko}%</b>${r.en != null ? `<span>${r.en}%</span>` : ""}</span>
        <span class="sr">한국어 ${r.ko}%${r.en != null ? `, 영어 ${r.en}%` : ""}</span>
      </li>`;
  }).join("");
  return `<section class="topics" aria-labelledby="tp-title">
      <div class="tp-head">
        <h4 id="tp-title">부정 리뷰가 말하는 불만</h4>
        <p class="legend"><span class="k ko">한국어</span>${both ? `<span class="k en">영어</span>` : ""}<span>불만 중 비중</span></p>
      </div>
      ${say ? `<p class="tp-say">${say}</p>` : ""}
      <ol class="tp-list">${items}</ol>
      ${ex ? `<blockquote class="tp-quote"><p>${esc(ex.text)}</p><cite>${esc(exTopic.label)} 불만, 한국어 부정 리뷰 (도움이 됨 ${num(ex.votes)})</cite></blockquote>` : ""}
      <p class="tp-foot">최근 부정 리뷰 한국어 ${num(t.ko_total)}개${both ? `와 영어 ${num(t.en_total)}개` : ""}에서 낱말 규칙으로 불만을 찾았어요
        (불만이 걸린 리뷰는 한국어 ${num(t.ko_topical)}개${both ? `, 영어 ${num(t.en_topical)}개` : ""}).
        비중은 언어마다 불만이 나온 횟수 전체를 100으로 본 값이라, 리뷰 길이가 달라도 비교할 수 있어요.
        두 언어 차이가 다른 게임들의 보통 차이보다 ${meta.criteria.topic_hot}%p 넘게 크고 우연으로 보기 어려울 때만 빨갛게 표시해요. 문맥은 다 알지 못해요.</p>
    </section>`;
}

// ── 게임 정보 (패널 아래쪽, 절취선 아래) ─────────────
// 서버가 그 게임의 스팀 상세 정보를 열 때만 받아 온다 (game_info.py)
const infoCache = new Map();
const KO_SAY = { voice: "음성까지 지원", text: "자막과 메뉴만 지원", none: "지원 안 함" };

// "2020년 12월 9일" → "6년 전"
function ageText(dateText) {
  const m = /(\d{4})년\s*(\d{1,2})월(?:\s*(\d{1,2})일)?/.exec(dateText || "");
  if (!m) return "";
  const then = new Date(+m[1], +m[2] - 1, +(m[3] || 1)), now = new Date();
  const months = (now.getFullYear() - then.getFullYear()) * 12 + now.getMonth() - then.getMonth()
               - (now.getDate() < then.getDate() ? 1 : 0);
  if (months < 0) return "";
  if (months < 1) return "최근";
  return months < 12 ? `${months}개월 전` : `${Math.floor(months / 12)}년 전`;
}

function infoHTML(d) {
  const rows = [];
  const add = (label, value, wide) => {
    if (value) rows.push(`<div${wide ? ` class="wide"` : ""}><dt>${label}</dt><dd>${value}</dd></div>`);
  };

  // 스팀에서 못 받았을 때는 음성까지 되는지 알 수 없다
  const ko = d.source === "db" && d.korean === "text" ? "지원 (음성 지원 여부는 몰라요)" : KO_SAY[d.korean];
  add("한국어", ko && esc(ko));
  add("플레이 방식", esc(d.modes.join(", ")));
  add("컨트롤러", d.controller && (d.controller === "full" ? "완벽 지원" : "일부 지원") + (d.gamepad_recommended ? ", 게임패드 권장" : ""));
  add("운영체제", esc(d.platforms.join(", ")));
  if (d.release) {
    const age = d.release.coming_soon ? "출시 예정" : ageText(d.release.date);
    add("출시", esc(d.release.date) + (age ? ` <span class="sub">${age}</span>` : ""));
  }
  const dev = d.developers.join(", "), pub = d.publishers.join(", ");
  if (dev && dev === pub) add("개발·배급", esc(dev));
  else { add("개발", esc(dev)); add("배급", esc(pub)); }
  if (d.metacritic) {
    const score = `${d.metacritic.score}점`;
    add("메타크리틱", d.metacritic.url
      ? `<a href="${esc(d.metacritic.url)}" target="_blank" rel="noopener" title="메타크리틱에서 보기">${score}</a>` : score);
  }
  add("한국 등급", esc(d.kr_rating || ""));
  const etc = [d.dlc ? `DLC ${num(d.dlc)}개` : "", d.achievements ? `도전 과제 ${num(d.achievements)}개` : "",
               d.in_app_purchase ? "앱 내 구매 있음" : "", d.family_sharing ? "가족 공유 가능" : ""].filter(Boolean);
  add("그 밖에", esc(etc.join(", ")), true);   // 길어서 두 칸에 걸쳐 쓴다

  return `<div class="info-head">
      <h4 id="info-title">게임 정보</h4>
      <a class="info-store" href="${esc(d.store_url)}" target="_blank" rel="noopener">스팀 상점에서 보기</a>
    </div>
    <div class="info-body${d.about ? "" : " solo"}">
      ${d.about ? `<p class="info-about">${esc(d.about)}</p>` : ""}
      ${rows.length ? `<dl class="info-list">${rows.join("")}</dl>` : ""}
    </div>
    ${d.note ? `<p class="info-msg">${esc(d.note)}</p>` : ""}`;
}

// 할인 기록과 따로 받아서, 먼저 온 쪽부터 채운다
async function fillInfo(panel, appid, no) {
  let html;
  try {
    let d = infoCache.get(appid);
    if (!d) {
      const r = await fetch(`/api/games/${appid}/info`);
      if (!r.ok) throw new Error(r.status);
      d = await r.json();
      if (d.source === "steam") infoCache.set(appid, d);   // 스팀에서 못 받은 건 다음에 열 때 다시 시도
    }
    html = infoHTML(d);
  } catch (err) {
    console.error("게임 정보 표시 실패", err);
    html = `<h4 id="info-title">게임 정보</h4><p class="info-msg">게임 정보를 불러오지 못했어요. 패널을 닫았다가 다시 열어 보세요.</p>`;
  }
  if (no !== histNo) return;                   // 그사이 다른 카드를 눌렀으면 버림
  panel.querySelector(".info").innerHTML = html;
}

// x 축 눈금: 기간 길이에 맞춰 날짜, 달, 해 단위로 고른다
function timeTicks(t0, t1, width) {
  const DAY = 864e5, span = t1 - t0, room = Math.max(2, Math.floor(width / 92));
  const ticks = [];
  if (span <= 120 * DAY) {
    const step = [1, 2, 7, 14, 28].find(s => span / (s * DAY) <= room) || 28;
    const d = new Date(t0); d.setHours(0, 0, 0, 0); if (d < t0) d.setDate(d.getDate() + 1);
    for (; d <= t1; d.setDate(d.getDate() + step)) ticks.push({ d: new Date(d), label: `${d.getMonth() + 1}월 ${d.getDate()}일` });
  } else if (span <= 4 * 365 * DAY) {
    const step = [1, 2, 3, 6, 12].find(s => span / (s * 30.44 * DAY) <= room) || 12;
    const d = new Date(t0.getFullYear(), t0.getMonth() + 1, 1);
    while (d.getMonth() % step) d.setMonth(d.getMonth() + 1);
    for (let i = 0; d <= t1; d.setMonth(d.getMonth() + step), i++) {
      const withYear = i === 0 || d.getMonth() === 0;
      ticks.push({ d: new Date(d), label: withYear ? `${d.getFullYear()}년 ${d.getMonth() + 1}월` : `${d.getMonth() + 1}월` });
    }
  } else {
    const step = [1, 2, 3, 5].find(s => span / (s * 365.25 * DAY) <= room) || 5;
    const d = new Date(t0.getFullYear() + 1, 0, 1);
    while (d.getFullYear() % step) d.setFullYear(d.getFullYear() + 1);
    for (; d <= t1; d.setFullYear(d.getFullYear() + step)) ticks.push({ d: new Date(d), label: `${d.getFullYear()}년` });
  }
  return ticks;
}

// 할인율 계단 차트를 그린다. 가로는 시간, 세로는 할인율(0~100%).
function drawChart(panel, d) {
  const box = panel.querySelector(".chart"), holder = box.querySelector(".ch-svg");
  const W = Math.max(260, holder.clientWidth), H = W < 520 ? 190 : 220;
  const M = { l: 40, r: 10, t: 24, b: 28 };
  const pw = W - M.l - M.r, ph = H - M.t - M.b;
  const pts = d.points.map(p => ({ ...p, d: parseT(p.t) }));
  const end = new Date(Math.max(parseT(d.until), pts[pts.length - 1].d.getTime() + 864e5));
  const t0 = pts[0].d, t1 = end;
  const x = t => M.l + (t - t0) / (t1 - t0) * pw;
  const y = c => M.t + (1 - c / 100) * ph;
  // 계단 하나 = 한 점부터 다음 점까지 (마지막은 오늘까지)
  const segs = pts.map((p, i) => ({ ...p, from: p.d, to: i + 1 < pts.length ? pts[i + 1].d : end }));

  let svg = "";
  for (const c of [25, 50, 75, 100]) {
    svg += `<line class="ch-grid" x1="${M.l}" x2="${W - M.r}" y1="${y(c)}" y2="${y(c)}"/>`;
  }
  for (const c of [0, 25, 50, 75, 100]) {
    svg += `<text class="ch-ytext" x="${M.l - 8}" y="${y(c) + 4}" text-anchor="end">${c}%</text>`;
  }
  svg += `<line class="ch-base" x1="${M.l}" x2="${W - M.r}" y1="${y(0)}" y2="${y(0)}"/>`;
  const ticks = timeTicks(t0, t1, pw);
  for (const tk of ticks) {
    const tx = x(tk.d);
    if (tx < M.l + 18 || tx > W - M.r - 18) continue;
    svg += `<line class="ch-grid" x1="${tx}" x2="${tx}" y1="${y(0)}" y2="${y(0) + 4}"/>`;
    svg += `<text class="ch-xtext" x="${tx}" y="${H - 8}" text-anchor="middle">${tk.label}</text>`;
  }

  let area = `M${x(segs[0].from)},${y(0)}`, line = "";
  segs.forEach((s, i) => {
    area += ` L${x(s.from)},${y(s.cut)} L${x(s.to)},${y(s.cut)}`;
    line += i === 0 ? `M${x(s.from)},${y(s.cut)}` : ` V${y(s.cut)}`;
    line += ` H${x(s.to)}`;
  });
  area += ` L${x(end)},${y(0)} Z`;
  svg += `<path class="ch-area" d="${area}"/><path class="ch-line" d="${line}"/>`;

  // 확인한 날 기록은 실제로 본 날에 점을 찍는다 (그 사이는 모름)
  if (d.kind === "check") {
    for (const s of segs) svg += `<circle class="ch-dot ${s.cut ? "" : "zero"}" cx="${x(s.from)}" cy="${y(s.cut)}" r="4"/>`;
  }

  // 가장 큰 할인 한 곳에만 숫자를 단다
  const top = d.stats.max_cut;
  if (top.cut > 0) {
    const s = segs.find(s => s.t === top.t) || segs.reduce((a, b) => (b.cut >= a.cut ? b : a));
    const lx = Math.min(Math.max((x(s.from) + x(s.to)) / 2, M.l + 22), W - M.r - 22);
    svg += `<text class="ch-peak" x="${lx}" y="${y(s.cut) - 8}" text-anchor="middle">-${s.cut}%</text>`;
  } else {
    svg += `<text class="ch-empty" x="${M.l + pw / 2}" y="${M.t + ph / 2}" text-anchor="middle">기록된 기간 동안 할인이 없었어요</text>`;
  }

  svg += `<g class="ch-active"></g><rect class="ch-hit" x="${M.l}" y="${M.t - 10}" width="${pw}" height="${ph + 10}"/>`;
  holder.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}" aria-hidden="true">${svg}</svg>`;

  // ── 커서·키보드로 기간 보기 ──
  const svgEl = holder.firstElementChild, active = svgEl.querySelector(".ch-active");
  const tip = box.querySelector(".ch-tip"), live = box.querySelector("[aria-live]");
  let cur = -1;
  function describe(s, i) {
    const when = d.kind === "change"
      ? (i + 1 < segs.length ? `${fmtDay(s.from)}부터 ${fmtDay(s.to)}까지` : `${fmtDay(s.from)}부터 지금까지`)
      : `${fmtDay(s.from)}에 확인`;
    return { when, value: s.cut ? `-${s.cut}%` : "정가" };
  }
  function show(i, fromKey) {
    cur = Math.max(0, Math.min(segs.length - 1, i));
    const s = segs[cur], x0 = x(s.from), x1 = x(s.to), { when, value } = describe(s, cur);
    active.innerHTML = `<rect class="ch-hover" x="${x0}" y="${M.t}" width="${Math.max(2, x1 - x0)}" height="${ph}"/>`
      + `<line class="ch-cross" x1="${x0}" x2="${x0}" y1="${M.t - 6}" y2="${y(0)}"/>`;
    tip.innerHTML = `<div><strong>${value}</strong> <span class="p">${won(s.price)}</span>${s.cut ? `<s>${won(s.regular)}</s>` : ""}</div><div>${when}</div>`;
    tip.hidden = false;
    const scale = svgEl.getBoundingClientRect().width / W;
    const mid = ((x0 + x1) / 2) * scale, tw = tip.offsetWidth;
    tip.style.left = Math.min(Math.max(mid - tw / 2, 0), box.clientWidth - tw) + "px";
    tip.style.top = Math.max(0, y(s.cut) * scale - tip.offsetHeight - 14) + "px";
    if (fromKey) live.textContent = `${when}, ${value}, ${won(s.price)}`;
  }
  function hide() { cur = -1; active.innerHTML = ""; tip.hidden = true; }
  const hit = svgEl.querySelector(".ch-hit");
  const pick = e => {
    const r = svgEl.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
    let i = segs.findIndex(s => px >= x(s.from) && px < x(s.to));
    if (i < 0) i = px < M.l ? 0 : segs.length - 1;
    if (i !== cur) show(i);
  };
  hit.addEventListener("pointermove", pick);
  hit.addEventListener("pointerdown", pick);     // 휴대폰에서 탭했을 때
  // 손가락은 떼는 순간 '벗어남'이 와서, 휴대폰에서는 다른 곳을 누를 때까지 설명을 남겨 둔다
  hit.addEventListener("pointerleave", e => { if (e.pointerType !== "touch") hide(); });
  box.onfocus = () => show(cur >= 0 ? cur : segs.length - 1, true);
  box.onblur = hide;
  box.onkeydown = e => {
    const keys = { ArrowLeft: cur - 1, ArrowRight: cur + 1, Home: 0, End: segs.length - 1 };
    if (e.key in keys) { e.preventDefault(); show(keys[e.key], true); }
  };
}

// 패널이 화면 밖으로 넘치면 보이도록 스크롤한다 (화면보다 길면 패널 맨 위를 맞춤)
function revealPanel(panel) {
  const r = panel.getBoundingClientRect(), vh = innerHeight;
  if (r.top >= 0 && r.bottom <= vh) return;
  const by = r.height > vh - 24 || r.top < 0 ? r.top - 12 : r.bottom - vh + 16;
  scrollBy({ top: by, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
}

// 누른 카드가 있는 줄의 마지막 카드 뒤에 패널을 놓고, 꼭지를 카드 가운데로 맞춘다
function placePanel() {
  const panel = $("history");
  const card = openId && $("grid").querySelector(`.card[data-appid="${openId}"]`);
  if (!panel || !card) return;
  panel.remove();
  let last = card, n = card.nextElementSibling;
  while (n && n.classList.contains("card") && n.offsetTop === card.offsetTop) { last = n; n = n.nextElementSibling; }
  last.after(panel);
  panel.style.setProperty("--notch", (card.offsetLeft + card.offsetWidth / 2 - panel.offsetLeft) + "px");
}

function closeHistory(returnFocus) {
  const card = openId && $("grid").querySelector(`.card[data-appid="${openId}"]`);
  if (card) {
    card.classList.remove("open");
    const btn = card.querySelector(".hist-btn");
    btn.setAttribute("aria-expanded", "false");
    if (returnFocus) btn.focus();
  }
  $("history")?.remove();
  openId = null; histData = null; histNo++;
}

async function openHistory(card) {
  const appid = card.dataset.appid;
  if (openId === appid) { closeHistory(true); return; }
  closeHistory(false);
  openId = appid;
  card.classList.add("open");
  card.querySelector(".hist-btn").setAttribute("aria-expanded", "true");

  const panel = document.createElement("section");
  panel.className = "history"; panel.id = "history";
  panel.setAttribute("aria-label", "자세히 보기");
  // 위: 할인 기록과 리뷰 반응, 아래: 게임 정보
  panel.innerHTML = `<div class="hist-part"><p class="hist-msg">할인 기록을 불러오는 중이에요.</p></div>
    <section class="info" aria-labelledby="info-title">
      <h4 id="info-title">게임 정보</h4><p class="info-msg">게임 정보를 불러오는 중이에요.</p>
    </section>`;
  $("grid").append(panel);
  placePanel();
  revealPanel(panel);

  const no = ++histNo;
  fillInfo(panel, appid, no);
  const part = panel.querySelector(".hist-part");
  try {
    let d = histCache.get(appid);
    if (!d) {
      const r = await fetch(`/api/games/${appid}/history`);
      if (!r.ok) throw new Error(r.status);
      d = withToday(await r.json());
      histCache.set(appid, d);
    }
    if (no !== histNo) return;                 // 그사이 다른 카드를 눌렀으면 버림
    histData = d;
    part.innerHTML = panelHTML(d);
    panel.setAttribute("aria-labelledby", "hist-title");
    drawChart(panel, d);
    panel.querySelector("#hist-title").focus({ preventScroll: true });
    revealPanel(panel);       // 내용이 채워져 길어졌으니 다시 화면 안으로
  } catch (err) {
    console.error("할인 기록 표시 실패", err);
    if (no !== histNo) return;
    part.innerHTML = `<div class="hist-head"><p class="hist-msg">할인 기록을 불러오지 못했어요. app.py가 실행 중인지 확인하고 다시 눌러 보세요.
      <button type="button" class="linkbtn" data-retry>다시 불러오기</button></p>
      <button type="button" class="hist-close" aria-label="자세히 보기 닫기">${ICON_CLOSE}</button></div>`;
  }
}

// 카드 아래쪽 어디를 눌러도 열린다. 링크, 설명 상자, 글자 드래그는 원래 동작을 따른다.
$("grid").addEventListener("click", e => {
  const panel = e.target.closest(".history");
  if (panel) {
    if (e.target.closest(".hist-close")) closeHistory(true);
    if (e.target.closest("[data-retry]")) { const id = openId; const c = $("grid").querySelector(`.card[data-appid="${id}"]`); closeHistory(false); if (c) openHistory(c); }
    return;
  }
  const card = e.target.closest(".card");
  if (!card) return;
  const heart = e.target.closest(".wish");
  if (heart) { toggleWish(card, heart); return; }
  if (e.target.closest(".hist-btn")) { openHistory(card); return; }
  if (!e.target.closest(".body") || e.target.closest("a, button, .hint")) return;
  if (String(getSelection()).trim()) return;
  openHistory(card);
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && openId && !e.defaultPrevented) closeHistory(true);
});

// ── 찜한 게임 소식 ─────────────────────────────
// 찜할 때(또는 지난번에 '확인'을 눌렀을 때) 적어 둔 가격·판단과 지금을 비교해서, 바뀐 점을 맨 위에 알려 준다.
// 바뀐 점이 없는 게임은 조용히 기준만 지금 값으로 바꾼다. 그래야 할인이 끝났다가 다시 시작해도 알려 줄 수 있다.
let news = [];       // [{ id, name, kind, text }] 보여 줄 소식 (중요한 것부터)
let newsNow = {};    // 게임번호 → 지금 값. '확인'을 누르면 이것을 새 기준으로 적는다
const NEWS_MAX = 5;  // 맨 위에 한 번에 보여 줄 소식 수 (나머지는 '그 밖에 N개')
const NEWS_ORDER = { low: 0, sale: 1, buy: 2, cheaper: 3, hold: 4 };

const snap = g => ({ final: g.final_price, discount: g.discount, verdict: g.verdict.code, low: atLow(g) });

// 게임 하나의 소식. 여러 가지가 겹치면 가장 중요한 하나만 (역대 최저가 > 할인 > 지금 구매 > 가격 내림 > 보류)
function newsOf(g, s) {
  if (!g.price_available) return null;
  const d = g.discount, now = `${won(g.final_price)}${d > 0 ? ` (-${d}%)` : ""}`;
  if (atLow(g) && !s.low) return { kind: "low", text: `지금 역대 최저가예요. ${now}` };
  if (d > 0 && !(s.discount > 0)) return { kind: "sale", text: `할인이 시작됐어요. ${now}` };
  if (d > s.discount) return { kind: "sale", text: `할인이 -${s.discount}%에서 -${d}%로 커졌어요. ${won(g.final_price)}` };
  if (g.verdict.code === "buy" && s.verdict !== "buy") return { kind: "buy", text: "판단이 '지금 구매'로 바뀌었어요." };
  if (s.final > 0 && g.final_price < s.final) return { kind: "cheaper", text: `가격이 ${won(s.final)}에서 ${won(g.final_price)}으로 내려갔어요.` };
  if (g.verdict.code === "hold" && s.verdict !== "hold") return { kind: "hold", text: "리뷰 반응이 나빠져서 판단이 '보류'로 바뀌었어요." };
  return null;
}

async function checkNews() {
  const ids = wishIds();
  if (!ids) return;
  let data;
  try {
    const r = await fetch("/api/wish?ids=" + ids);
    if (!r.ok) return;
    data = await r.json();
  } catch { return; }          // 소식은 덤이라, 못 받으면 조용히 넘어간다
  news = []; newsNow = {};
  for (const g of data.items) {
    const id = String(g.appid), s = wish[id];
    if (!s) continue;
    const n = newsOf(g, s);
    if (n) { news.push({ id, name: g.name, ...n }); newsNow[id] = snap(g); }
    else wish[id] = { ...s, ...snap(g) };
  }
  saveWish();
  news.sort((a, b) => NEWS_ORDER[a.kind] - NEWS_ORDER[b.kind]);
  renderNews();
}

function renderNews() {
  const box = $("news");
  if (!news.length) { box.hidden = true; box.innerHTML = ""; return; }
  const more = news.length - NEWS_MAX;
  box.innerHTML = `
    <h2><svg viewBox="2 4 20 17.5" aria-hidden="true"><path d="${HEART}"/></svg>찜한 게임 ${news.length}개에 새 소식이 있어요</h2>
    <ul>${news.slice(0, NEWS_MAX).map(n => `<li class="${n.kind}"><b>${esc(n.name)}</b> ${esc(n.text)}</li>`).join("")}</ul>
    ${more > 0 ? `<p class="news-more">그 밖에 ${more}개가 더 있어요.</p>` : ""}
    <div class="news-actions">
      <button type="button" class="news-open">찜한 게임 보기</button>
      <button type="button" class="news-ok">확인</button>
    </div>`;
  box.hidden = false;
}

// '확인': 지금 값을 새 기준으로 적고 소식을 닫는다. 다음에는 그 뒤로 바뀐 것만 알려 준다
function seeNews() {
  for (const [id, now] of Object.entries(newsNow)) if (wish[id]) wish[id] = { ...wish[id], ...now };
  saveWish();
  news = []; newsNow = {};
  renderNews();
}

$("news").addEventListener("click", e => {
  if (e.target.closest(".news-ok")) {
    seeNews();
    $("views").querySelector('[data-view="wish"]')?.focus();   // 소식이 사라져도 키보드 위치를 잃지 않게
  } else if (e.target.closest(".news-open")) {
    seeNews();
    state.view = "wish";
    reload();
    $("views").querySelector('[data-view="wish"]')?.focus();
  }
});

// 찜하기 / 찜 해제. 찜할 때의 가격과 판단을 같이 적어 둔다
function toggleWish(card, btn) {
  const id = card.dataset.appid, g = itemsById.get(id);
  if (wish[id]) delete wish[id];
  else if (g) wish[id] = { at: TODAY, ...snap(g) };
  else return;
  saveWish();
  const on = !!wish[id];
  btn.setAttribute("aria-pressed", on);
  btn.title = on ? "찜 해제" : "찜하기";
  btn.classList.toggle("pop", on);
  if (!on && news.some(n => n.id === id)) {   // 소식에 있던 게임을 해제하면 소식에서도 뺀다
    news = news.filter(n => n.id !== id);
    delete newsNow[id];
    renderNews();
  }
  // 찜한 게임을 보다가 해제하면 목록을 다시 받는다 (카드가 빠지고 판단별 숫자도 같이 맞춰진다)
  if (state.view === "wish" && !on) { reload(); return; }
  // 그 밖에는 보이는 카드가 지금 조건에 맞는 게임이라, '찜한 게임' 숫자만 하나 더하거나 빼면 된다
  renderViews({ ...lastViews, wish: Math.max(0, (lastViews.wish || 0) + (on ? 1 : -1)) });
}
// 창 너비가 바뀌면 줄 구성이 달라지니 패널 자리와 차트를 다시 맞춘다
let resizeFrame, gridWidth = 0;
new ResizeObserver(([entry]) => {
  const w = Math.round(entry.contentRect.width);
  if (w === gridWidth) return;                 // 높이만 바뀐 경우(표 펼치기, 더 보기)는 무시
  gridWidth = w;
  cancelAnimationFrame(resizeFrame);
  resizeFrame = requestAnimationFrame(() => {
    if (!openId) return;
    placePanel();
    const panel = $("history");
    if (panel && histData) drawChart(panel, histData);
  });
}).observe($("grid"));

// ── 서버에서 받아오기 ──────────────────────────
async function fetchGames(pageNo) {
  const p = new URLSearchParams({ ...state, page: pageNo });
  const ids = wishIds();
  if (ids) p.set("wish", ids);
  const r = await fetch("/api/games?" + p);
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

// 조건이 바뀌었을 때: 1페이지부터 새로 받는다
async function reload() {
  writeURL();
  const no = ++requestNo;
  $("grid").setAttribute("aria-busy", "true");
  try {
    const data = await fetchGames(1);
    if (no !== requestNo) return;      // 그사이 조건이 또 바뀌었으면 이 응답은 버림
    page = 1; total = data.total; shown = data.items.length;
    closeHistory(false);
    itemsById.clear();
    data.items.forEach(g => itemsById.set(String(g.appid), g));
    $("grid").innerHTML = data.items.length ? data.items.map(cardHTML).join("") : emptyHTML();
    renderFilters(data.counts);
    renderViews(data.views);
    renderStatus();
    renderMore();
  } catch (err) {
    if (no === requestNo) showError();
  } finally {
    if (no === requestNo) $("grid").removeAttribute("aria-busy");
  }
}

function emptyHTML() {
  if (state.view === "wish" && !wishIds()) {
    return `<p class="empty">아직 찜한 게임이 없어요. 카드 제목 옆의 ♡를 누르면 여기에 모여요.</p>`;
  }
  if (state.view === "wish") return `<p class="empty">찜한 게임 중 조건에 맞는 게임이 없어요. 조건을 지워 보세요.</p>`;
  return `<p class="empty">조건에 맞는 게임이 없어요. ${/[가-힣]/.test(state.q) ? "스팀에 영어 이름으로 등록된 게임은 영어로 찾아보세요." : "검색어를 줄이거나 조건을 지워 보세요."}</p>`;
}

// "더 보기": 다음 페이지를 받아서 아래에 붙인다
async function loadMore() {
  const no = requestNo;
  const btn = $("more").querySelector("button");
  if (btn) { btn.disabled = true; btn.textContent = "불러오는 중"; }
  try {
    const data = await fetchGames(page + 1);
    if (no !== requestNo) return;
    page += 1; shown += data.items.length; total = data.total;
    data.items.forEach(g => itemsById.set(String(g.appid), g));
    $("grid").insertAdjacentHTML("beforeend", data.items.map(cardHTML).join(""));
    placePanel();          // 마지막 줄이 채워지면 패널 자리가 바뀔 수 있다
    renderMore();
  } catch (err) {
    if (btn) { btn.disabled = false; btn.textContent = "다시 시도"; }
  }
}

// ── 조작 ──────────────────────────────────────
let typing;
$("q").addEventListener("input", e => {
  clearTimeout(typing);
  typing = setTimeout(() => { state.q = e.target.value.trim(); reload(); }, 250);   // 입력이 멈추면 검색
});
$("genre").addEventListener("change", e => { state.genre = e.target.value; reload(); });
$("sort").addEventListener("change", e => { state.sort = e.target.value; reload(); });
$("ko").addEventListener("change", e => { state.ko = e.target.checked ? "1" : ""; reload(); });
$("adult").addEventListener("change", e => { state.adult = e.target.checked ? "hide" : ""; reload(); });
$("filters").addEventListener("click", e => {
  const b = e.target.closest("button");
  if (!b || b.disabled) return;
  state.verdict = b.dataset.code;
  reload();
});
$("views").addEventListener("click", e => {
  const b = e.target.closest("button");
  if (!b || b.disabled) return;
  const v = VIEWS.find(x => x.code === b.dataset.view);
  if (state.view === v.code) {               // 같은 묶음을 다시 누르면 끈다
    state.view = "";
    if (v.sort && state.sort === v.sort) state.sort = DEFAULTS.sort;
  } else {
    state.view = v.code;
    if (v.sort) state.sort = v.sort;          // 차이가 큰 게임부터 보이게 (찜한 게임은 정렬 그대로)
  }
  syncInputs();
  reload();
});
$("status").addEventListener("click", e => {
  if (!e.target.closest("#reset")) return;
  // 모아보기가 바꿔 놓은 정렬이면 같이 되돌리고, 직접 고른 정렬은 그대로 둔다
  const v = VIEWS.find(x => x.code === state.view);
  Object.assign(state, DEFAULTS, { sort: v && state.sort === v.sort ? DEFAULTS.sort : state.sort });
  syncInputs();
  reload();
});
$("more").addEventListener("click", e => {
  if (e.target.closest("button")) loadMore();
});

async function init() {
  readURL();
  loadWish();
  checkNews();
  try {
    meta = await fetch("/api/meta").then(r => { if (!r.ok) throw new Error(r.status); return r.json(); });
  } catch (err) {
    showError();
    return;
  }
  $("genre").insertAdjacentHTML("beforeend",
    meta.genres.map(x => `<option value="${x.id}">${esc(x.name)} (${num(x.count)})</option>`).join(""));
  $("lede").textContent = `스팀 유료 게임 ${num(meta.total)}개의 할인 정보와 한국 유저 반응을 같이 보고, 지금 살지 기다릴지 정하세요.`;
  // 성인 표시용 태그를 아직 안 모았으면(crawl_store.py --adult 전) 스위치를 감춘다
  $("adult-wrap").hidden = !meta.adult_total;
  if (!meta.adult_total) state.adult = "";
  if (!VIEWS.some(v => v.code === state.view)) state.view = "";   // 주소창에 잘못 적힌 모아보기는 무시
  syncInputs();
  renderFound();
  renderFooter();
  reload();
}
init();
