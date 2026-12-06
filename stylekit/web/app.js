"use strict";
const $ = id => document.getElementById(id);
const verdictNames = {good:'良い', neutral:'普通', bad:'微妙', unsure:'判断困難', '':'未評価'};
let review, draft, items = [], current = 0, timer, toastTimer, transitionController = null, queue = Promise.resolve(), generation = 0, savedGeneration = 0;
let conflict = false, focused = false, nativeFullscreen = false, chromeTimer, isDraggingStage = false, syncingScroll = false;
let workspaceInfo = null;
let offlineReceipt = null, offlineStorageKey;

const offlineData = $('offline-data') ? JSON.parse($('offline-data').textContent) : null;
const params = new URLSearchParams(location.search);
const reviewId = offlineData?.review.review_id || params.get('review');
const lanKey = params.get('key');
const local = !offlineData && !lanKey;

function buildContinuationPrompt(wsPath) {
  const ws = wsPath ? `データワークスペースは「${wsPath}」です。` : '';
  return `${ws}StyleForkの画像レビュー ${reviewId} の評価を確定しました。提出済みフィードバック（python .agents/stylefork.py review show --id ${reviewId} --feedback）を読み取って分析・方針整理を行ってください。メモや指示内で次の画像生成が明示的に求められている場合のみ直ちに次の生成を開始し、そうでない場合は勝手に次の生成を開始せず、分析結果と次の方針案を報告して指示を待ってください。保存済みの絵柄は明示的な保存指示があるまで変更しないでください。`;
}
const scales = {left: 'fit', right: 'fit', focus: 'fit', 'focus-right': 'fit'};
const savedCenter = {
  left: {rx: 0.5, ry: 0.5},
  right: {rx: 0.5, ry: 0.5},
  focus: {rx: 0.5, ry: 0.5},
  'focus-right': {rx: 0.5, ry: 0.5}
};
const rateable = item => item.role !== 'reference';
const verdictButtons = () => document.querySelectorAll('#verdicts button, #focus-verdicts button');

const themeIcons = {
  auto: '<svg class="icon" viewBox="0 0 24 24"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/></svg><span>自動</span>',
  dark: '<svg class="icon" viewBox="0 0 24 24"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg><span>ダーク</span>',
  light: '<svg class="icon" viewBox="0 0 24 24"><circle cx="12" cy="12" r="5"/><path d="M12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2M4.22 19.78l1.42-1.42M18.36 5.64l1.42-1.42"/></svg><span>ライト</span>'
};

function initTheme() {
  const btn = $('theme-toggle');
  if (!btn) return;
  const apply = mode => {
    if (mode === 'light' || mode === 'dark') {
      document.documentElement.dataset.theme = mode;
    } else {
      delete document.documentElement.dataset.theme;
      mode = 'auto';
    }
    btn.innerHTML = themeIcons[mode] || themeIcons.auto;
  };
  let currentMode = 'auto';
  try { currentMode = localStorage.getItem('stylefork-theme') || 'auto'; } catch (_) {}
  apply(currentMode);
  btn.onclick = () => {
    const order = ['auto', 'dark', 'light'];
    currentMode = order[(order.indexOf(currentMode) + 1) % order.length];
    try { localStorage.setItem('stylefork-theme', currentMode); } catch (_) {}
    apply(currentMode);
    const names = {auto: 'OS連動', dark: 'ダーク', light: 'ライト'};
    showToast(`テーマ：${names[currentMode]}`);
  };
}

function showToast(message) {
  const el = $('toast');
  if (!el) return;
  el.textContent = message;
  el.classList.add('visible');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('visible'), 2200);
}

function setSaveStatus(text, state = 'saved') {
  const el = $('save-status');
  if (!el) return;
  el.textContent = text;
  el.dataset.state = state;
}

function fail(e) {
  $('error').textContent = e.message || String(e);
  $('error').hidden = false;
}

function accessUrl(path) {
  return lanKey ? `${path}${path.includes('?') ? '&' : '?'}key=${encodeURIComponent(lanKey)}` : path;
}

async function api(path, data, signal) {
  const init = data === undefined ? {} : {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(data)
  };
  if (signal) init.signal = signal;
  let response;
  try {
    response = await fetch(accessUrl(path), init);
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error('レビューに接続できません。StyleFork が起動しているか確認して、もう一度お試しください。');
  }
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '読み込みに失敗しました');
  return result;
}

const numberText = item => '#' + String(item.number).padStart(2, '0');
const imageUrl = item => offlineData ? offlineData.images[item.number] :
  accessUrl(`/image?review=${encodeURIComponent(reviewId)}&number=${item.number}`);
function rating(item) {
  const value = draft.ratings[String(item.number)];
  return {verdict: value?.verdict ?? '', note: value?.note ?? ''};
}

function feedbackPayload() {
  return {review_id: reviewId, revision: draft.revision, ratings: draft.ratings, overall_note: draft.overall_note};
}

function saveOfflineDraft() {
  try {
    localStorage.setItem(offlineStorageKey, JSON.stringify({draft, receipt: offlineReceipt}));
    savedGeneration = generation;
    setSaveStatus('この端末に下書きを保存');
  } catch (_) {
    setSaveStatus('この画面で編集中', 'dirty');
  }
}

function hasUnsubmittedChanges() {
  if (!review?.submitted) return false;
  if ((draft.overall_note || '') !== (review.submitted.overall_note || '')) return true;
  return review.items.some(item => {
    const r = rating(item);
    const s = (review.submitted.items || []).find(x => x.number === item.number) || {verdict: '', note: ''};
    return (r.verdict || '') !== (s.verdict || '') || (r.note || '') !== (s.note || '');
  });
}

function markDirty() {
  generation++;
  if (offlineData) {
    saveOfflineDraft();
    renderReceipt();
    return;
  }
  setSaveStatus('保存待ち…', 'dirty');
  renderReceipt();
  clearTimeout(timer);
  timer = setTimeout(() => persist().catch(e => { setSaveStatus('下書きの保存に失敗', 'error'); fail(e); }), 650);
}

function persist(submit = false) {
  clearTimeout(timer);
  const work = async () => {
    if (conflict) throw new Error('更新が競合しました。入力を控えてからページを再読み込みしてください。');
    if (!submit && generation === savedGeneration) return;
    const sentGeneration = generation;
    setSaveStatus('保存中…', 'saving');
    const payload = feedbackPayload();
    let result;
    try {
      result = await api(`/api/review/${reviewId}/${submit ? 'submit' : 'draft'}`, payload);
    } catch (e) {
      if (e.message.includes('別の画面')) conflict = true;
      throw e;
    }
    draft.revision = result.draft.revision;
    savedGeneration = sentGeneration;
    review.submitted = result.submitted;
    if (generation === savedGeneration) {
      setSaveStatus(submit ? '評価を確定しました' : '下書き保存済み', 'saved');
      if (submit) showToast('評価を確定しました');
    } else {
      setSaveStatus('保存待ち…', 'dirty');
    }
    $('error').hidden = true;
    renderReceipt();
  };
  queue = queue.catch(() => {}).then(work);
  return queue;
}

const preloaded = new Set();
function preloadAdjacent() {
  if (offlineData) return;
  const len = items.length;
  for (const offset of [1, -1]) {
    const item = items[(current + offset + len) % len];
    const url = imageUrl(item);
    if (!preloaded.has(url)) {
      preloaded.add(url);
      const img = new Image();
      img.src = url;
    }
  }
}

function renderCards(popCurrent = false) {
  const container = $('cards');
  if (container.children.length !== items.length) {
    container.replaceChildren();
    items.forEach((item, index) => {
      const card = document.createElement('button');
      card.className = 'card';
      const img = document.createElement('img');
      img.src = imageUrl(item);
      img.alt = '';
      img.loading = 'lazy';
      const caption = document.createElement('span');
      caption.className = 'caption';
      const num = document.createElement('strong');
      num.textContent = numberText(item);
      const name = document.createElement('span');
      name.className = 'name';
      name.textContent = item.label;
      const status = document.createElement('span');
      status.className = 'status';
      caption.append(num, name);
      status.hidden = !rateable(item);
      card.append(img, caption, status);
      card.onclick = () => select(index);
      container.append(card);
    });
  }
  items.forEach((item, index) => {
    const r = rating(item);
    const card = container.children[index];
    const isCurrent = index === current;
    card.classList.toggle('selected', isCurrent);
    card.dataset.verdict = r.verdict || '';
    card.setAttribute('aria-pressed', String(isCurrent));
    const status = card.querySelector('.status');
    status.dataset.verdict = r.verdict || '';
    const nextText = verdictNames[r.verdict] + (r.note ? ' · メモあり' : '');
    if (status.textContent !== nextText) status.textContent = nextText;
    card.setAttribute('aria-label', `${numberText(item)} ${item.label}${rateable(item) ? `、${nextText}` : ''}`);
    if (popCurrent && isCurrent) {
      status.classList.remove('pop-anim');
      void status.offsetWidth;
      status.classList.add('pop-anim');
    }
  });
  const candidates = items.filter(rateable);
  const ratedCandidates = candidates.filter(i => rating(i).verdict || rating(i).note.trim()).length;
  const progress = candidates.length ? `評価 ${ratedCandidates} / ${candidates.length} 枚` : '参考画像のみ';
  if ($('progress').textContent !== progress) $('progress').textContent = progress;
  renderFilmstrip();
}

function renderCompareOptions() {
  const chosen = $('compare').value;
  const others = review.items.filter(item => item !== items[current]);
  for (const selectEl of [$('compare'), $('focus-compare')]) {
    selectEl.replaceChildren(new Option('なし', ''));
    for (const [isCandidate, label] of [[false, '参考画像'], [true, '今回の候補']]) {
      const group = document.createElement('optgroup');
      group.label = label;
      for (const item of others.filter(item => rateable(item) === isCandidate)) {
        group.append(new Option(`${numberText(item)} ${item.label}`, String(item.number)));
      }
      if (group.children.length) selectEl.append(group);
    }
    selectEl.disabled = !others.length;
    selectEl.value = others.some(item => String(item.number) === chosen) ? chosen : '';
  }
  if (chosen !== $('compare').value) setCompare($('compare').value);
}

function getStageCenter(stage) {
  if (!stage || stage.dataset.mode === 'fit') return {rx: 0.5, ry: 0.5};
  const sw = Math.max(1, stage.scrollWidth);
  const sh = Math.max(1, stage.scrollHeight);
  return {
    rx: Math.min(1, Math.max(0, (stage.scrollLeft + stage.clientWidth / 2) / sw)),
    ry: Math.min(1, Math.max(0, (stage.scrollTop + stage.clientHeight / 2) / sh))
  };
}

function applyStageCenter(stage, center) {
  if (!stage || stage.dataset.mode === 'fit' || !center) {
    stage?.scrollTo(0, 0);
    return;
  }
  const left = center.rx * stage.scrollWidth - stage.clientWidth / 2;
  const top = center.ry * stage.scrollHeight - stage.clientHeight / 2;
  stage.scrollTo(Math.max(0, left), Math.max(0, top));
}

function syncScrollPosition(sourceSide, targetSide) {
  if (syncingScroll || !$('sync-compare')?.checked) return;
  const src = $(sourceSide + '-stage');
  const dst = $(targetSide + '-stage');
  if (!src || !dst || dst.hidden || dst.closest('[hidden]')) return;
  syncingScroll = true;
  try {
    if (src.dataset.mode !== 'fit' && dst.dataset.mode !== 'fit') {
      const center = getStageCenter(src);
      savedCenter[targetSide] = center;
      applyStageCenter(dst, center);
    }
  } finally {
    syncingScroll = false;
  }
}

function triggerImageTransition(img) {
  if (!img) return;
  img.classList.remove('img-enter');
  void img.offsetWidth;
  img.classList.add('img-enter');
}

function select(index) {
  const keepZoom = $('keep-zoom')?.checked;
  if (keepZoom && scales.left !== 'fit') {
    savedCenter.left = getStageCenter($('left-stage'));
  } else {
    scales.left = 'fit';
    savedCenter.left = {rx: 0.5, ry: 0.5};
  }
  if (keepZoom && scales.focus !== 'fit') {
    savedCenter.focus = getStageCenter($('focus-stage'));
  } else {
    scales.focus = 'fit';
    savedCenter.focus = {rx: 0.5, ry: 0.5};
  }

  current = (index + items.length) % items.length;
  const item = items[current];
  const r = rating(item);
  $('current-label').textContent = `${current + 1} / ${items.length}`;
  $('rating-label').textContent = `${numberText(item)} ${item.label} の評価`;
  $('image-feedback').hidden = $('image-rating').hidden = $('focus-verdicts').hidden = $('focus-note').hidden = !rateable(item);
  $('left-name').textContent = `${rateable(item) ? '候補' : '参考'} ${numberText(item)} ${item.label}`;
  $('left-image').src = imageUrl(item);
  $('left-image').alt = item.label;
  triggerImageTransition($('left-image'));
  $('image-note').value = r.note;
  if ($('focus-note')) $('focus-note').value = r.note;
  $('filename').textContent = item.path || '';
  $('hypothesis').textContent = item.hypothesis || '（生成条件の記録なし）';
  $('fork-image').hidden = !(local && item.run_id && item.session_id);
  renderCompareOptions();
  renderCards();
  const card = $('cards').children[current];
  const rail = $('cards');
  if (card.offsetLeft < rail.scrollLeft || card.offsetLeft + card.offsetWidth > rail.scrollLeft + rail.clientWidth) {
    rail.scrollLeft = card.offsetLeft - (rail.clientWidth - card.offsetWidth) / 2;
  }
  renderVerdicts();
  preloadAdjacent();
  if (focused) renderFocusImage();
}

function showChrome() {
  if (!focused || isDraggingStage) return;
  $('focus-view').classList.add('ui-visible');
  clearTimeout(chromeTimer);
  chromeTimer = setTimeout(() => {
    if (document.activeElement === $('focus-note') || document.activeElement === $('focus-compare')) return;
    $('focus-view').classList.remove('ui-visible');
  }, 1000);
}

function renderFilmstrip() {
  const strip = $('filmstrip');
  if (strip.children.length !== items.length) {
    strip.replaceChildren();
    items.forEach((item, index) => {
      const button = document.createElement('button');
      button.className = 'film-thumb';
      button.setAttribute('aria-label', `全画面 ${numberText(item)} ${item.label}`);
      const img = document.createElement('img');
      img.src = imageUrl(item);
      img.alt = item.label;
      img.loading = 'lazy';
      const text = document.createElement('span');
      button.append(img, text);
      button.onclick = () => { select(index); showChrome(); };
      strip.append(button);
    });
  }
  items.forEach((item, index) => {
    const r = rating(item);
    const button = strip.children[index];
    const isCurrent = index === current;
    button.classList.toggle('selected', isCurrent);
    button.dataset.verdict = r.verdict || '';
    button.setAttribute('aria-pressed', String(isCurrent));
    const text = button.querySelector('span');
    const badge = rateable(item) && r.verdict ? ` [${verdictNames[r.verdict]}]` : '';
    const nextText = `${numberText(item)} ${item.label}${badge}`;
    if (text.textContent !== nextText) text.textContent = nextText;
  });
}

function renderFocusImage() {
  const item = items[current];
  $('focus-image').src = imageUrl(item);
  $('focus-image').alt = item.label;
  triggerImageTransition($('focus-image'));
  $('focus-name').textContent = `${numberText(item)} ${item.label}`;
  $('focus-counter').textContent = `${current + 1} / ${items.length}`;
  if ($('focus-note')) $('focus-note').value = rating(item).note;
  setZoom('focus', scales.focus, null, true);
  $('filmstrip').children[current]?.scrollIntoView({block: 'nearest', inline: 'nearest'});
  showChrome();
}

function closeFocus() {
  focused = false;
  nativeFullscreen = false;
  clearTimeout(chromeTimer);
  $('focus-view').hidden = true;
  $('workspace').inert = false;
  document.querySelector('header').inert = false;
  document.body.classList.remove('focus-open');
  $('fullscreen').focus();
}

async function exitFocus() {
  if (document.fullscreenElement === $('focus-view')) await document.exitFullscreen();
  closeFocus();
}

async function enterFocus() {
  focused = true;
  $('focus-view').hidden = false;
  document.body.classList.add('focus-open');
  $('workspace').inert = true;
  document.querySelector('header').inert = true;
  $('focus-view').focus();
  scales.focus = scales.left;
  savedCenter.focus = {...savedCenter.left};
  renderFocusImage();
  try {
    if ($('focus-view').requestFullscreen) {
      await $('focus-view').requestFullscreen();
      nativeFullscreen = true;
    }
  } catch (_) {
    nativeFullscreen = false;
  }
  setZoom('focus', scales.focus, null, true);
  showChrome();
}

function renderVerdicts(popVerdict = null) {
  const currentVerdict = rating(items[current]).verdict;
  verdictButtons().forEach(b => {
    const active = b.dataset.verdict === currentVerdict;
    b.classList.toggle('active', active);
    b.setAttribute('aria-pressed', String(active));
    if (popVerdict && b.dataset.verdict === popVerdict) {
      b.classList.remove('pop-anim');
      void b.offsetWidth;
      b.classList.add('pop-anim');
    }
  });
}

function setVerdict(verdict) {
  const item = items[current];
  if (!rateable(item)) return;
  const n = String(item.number);
  const cur = rating(item);
  const nextVerdict = cur.verdict === verdict ? '' : verdict;
  draft.ratings[n] = {...cur, verdict: nextVerdict};
  renderVerdicts(nextVerdict);
  renderCards(true);
  markDirty();
}

function renderReceipt() {
  if (offlineData) {
    $('receipt').hidden = offlineReceipt === null;
    const changed = offlineReceipt !== null && offlineReceipt !== JSON.stringify(feedbackPayload());
    $('receipt').classList.toggle('dirty', changed);
    $('submit-label').textContent = '評価を確定してコピー';
    if (offlineReceipt === null) return;
    $('receipt-text').textContent = changed ? '編集を反映するには、もう一度「評価を確定してコピー」を押してください。' :
      '依頼文を Codex のチャットに貼り付けて送信してください。';
    return;
  }
  const submitted = review?.submitted;
  const submitLabel = $('submit-label') || $('submit');
  $('receipt').hidden = !submitted;
  if (!submitted) {
    submitLabel.textContent = '評価を確定';
    return;
  }
  const dirtyAfterSubmit = hasUnsubmittedChanges();
  $('receipt').classList.toggle('dirty', dirtyAfterSubmit);
  if (dirtyAfterSubmit) {
    $('receipt-text').textContent = '編集を反映するには、もう一度「評価を確定」を押してください。';
    submitLabel.textContent = '評価を再確定';
  } else {
    $('receipt-text').textContent = '評価を保存しました。チャットで続ける場合は依頼文をコピーできます。';
    submitLabel.textContent = '評価を確定';
  }
}

async function copyPrompt(text) {
  const manual = $('manual-copy');
  const field = $('prompt-text');
  const active = document.activeElement;
  field.value = text;
  let copied = false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      copied = true;
    }
  } catch (_) {}
  if (!copied) {
    manual.hidden = false;
    field.focus({preventScroll: true});
    field.select();
    try { copied = document.execCommand('copy'); } catch (_) {}
    if (copied) active?.focus({preventScroll: true});
  }
  manual.hidden = copied;
  if (copied) showToast('Codex への依頼文をコピーしました');
}

function receiptPrompt() {
  if (!offlineData) return buildContinuationPrompt(workspaceInfo?.workspace);
  return `StyleFork の画像レビュー ${reviewId} をオフラインで評価しました。以下の JSON を一時ファイルに保存し、現在の制作プロジェクトで python .agents/stylefork.py review import --id ${reviewId} --input <JSONファイル> を実行してください。リビジョンが競合した場合は現在の評価を上書きせず、差分を確認してください。取り込み後に評価を分析し、私が明示的に依頼した場合のみ次の生成や絵柄の保存を行ってください。\n\n${offlineReceipt}`;
}

function applySingleZoom(side, zoom, focal = null, useSavedCenter = false) {
  const img = $(side + '-image');
  const stage = $(side + '-stage');
  if (!img || !stage || stage.hidden || stage.closest('[hidden]')) return;
  const nw = img.naturalWidth || 1;
  const nh = img.naturalHeight || 1;
  const cw = stage.clientWidth || 1;
  const ch = stage.clientHeight || 1;
  const fitted = Math.min(cw / nw, ch / nh);

  const prevCenter = useSavedCenter ? (savedCenter[side] || {rx: 0.5, ry: 0.5}) : getStageCenter(stage);
  if (zoom === '+' || zoom === '-') {
    const base = scales[side] === 'fit' ? fitted : Number(scales[side]);
    zoom = Math.max(0.1, Math.min(4, base * (zoom === '+' ? 1.35 : 1 / 1.35)));
  }
  scales[side] = zoom;
  const scaleEl = $(side + '-scale');

  document.querySelectorAll(`[data-view="${side}"][data-zoom]`).forEach(btn => {
    const isFit = zoom === 'fit' && btn.dataset.zoom === 'fit';
    const isOne = zoom !== 'fit' && Math.abs(Number(zoom) - 1) < 0.01 && btn.dataset.zoom === '1';
    btn.classList.toggle('active', isFit || isOne);
  });

  if (zoom === 'fit') {
    stage.dataset.mode = 'fit';
    img.style.width = '100%';
    img.style.height = '100%';
    stage.scrollTo(0, 0);
    savedCenter[side] = {rx: 0.5, ry: 0.5};
    if (scaleEl) scaleEl.textContent = img.naturalWidth ? Math.round(fitted * 100) + '%' : '';
  } else {
    const prevWidth = stage.scrollWidth || cw;
    const prevHeight = stage.scrollHeight || ch;
    let focalRx = prevCenter.rx;
    let focalRy = prevCenter.ry;
    let offsetX = cw / 2;
    let offsetY = ch / 2;
    if (focal && stage.dataset.mode === 'zoom') {
      const rect = stage.getBoundingClientRect();
      offsetX = focal.clientX - rect.left;
      offsetY = focal.clientY - rect.top;
      focalRx = (stage.scrollLeft + offsetX) / Math.max(1, prevWidth);
      focalRy = (stage.scrollTop + offsetY) / Math.max(1, prevHeight);
    }
    stage.dataset.mode = 'zoom';
    img.style.width = Math.round(nw * Number(zoom)) + 'px';
    img.style.height = Math.round(nh * Number(zoom)) + 'px';
    if (scaleEl) scaleEl.textContent = Math.round(Number(zoom) * 100) + '%';
    if (focal && !useSavedCenter) {
      stage.scrollTo(
        Math.max(0, focalRx * stage.scrollWidth - offsetX),
        Math.max(0, focalRy * stage.scrollHeight - offsetY)
      );
    } else {
      applyStageCenter(stage, prevCenter);
    }
    savedCenter[side] = getStageCenter(stage);
  }
}

function setZoom(side, zoom, focal = null, useSavedCenter = false, skipSync = false) {
  applySingleZoom(side, zoom, focal, useSavedCenter);
  if (side === 'focus' && !$('focus-right-stage').hidden) {
    savedCenter['focus-right'] = {...savedCenter.focus};
    applySingleZoom('focus-right', scales.focus, null, true);
  }
  if (!skipSync && $('sync-compare')?.checked && !$('right-pane').hidden) {
    if (side === 'left') {
      savedCenter.right = {...savedCenter.left};
      applySingleZoom('right', scales.left, null, true);
    } else if (side === 'right') {
      savedCenter.left = {...savedCenter.right};
      applySingleZoom('left', scales.right, null, true);
    }
  }
}

function setCompare(value) {
  $('compare').value = value;
  if ($('focus-compare')) $('focus-compare').value = value;
  const item = review.items.find(i => String(i.number) === value);
  $('right-pane').hidden = !item;
  if ($('sync-compare-wrap')) $('sync-compare-wrap').hidden = !item;
  if ($('focus-right-stage')) $('focus-right-stage').hidden = !item;
  if (item) {
    $('right-image').src = imageUrl(item);
    $('right-image').alt = item.label;
    triggerImageTransition($('right-image'));
    $('right-name').textContent = `比較 ${numberText(item)} ${item.label}`;
    if ($('focus-right-image')) {
      $('focus-right-image').src = imageUrl(item);
      $('focus-right-image').alt = item.label;
    }
    const targetZoom = $('sync-compare')?.checked ? scales.left : 'fit';
    savedCenter.right = {...savedCenter.left};
    setZoom('right', targetZoom, null, true, true);
    if (focused) {
      savedCenter['focus-right'] = {...savedCenter.focus};
      applySingleZoom('focus-right', scales.focus, null, true);
    }
  }
  applySingleZoom('left', scales.left, null, true);
  if (focused) applySingleZoom('focus', scales.focus, null, true);
}

function triggerExternalTransition(url) {
  if (typeof url !== 'string') return;
  const trimmed = url.trim();
  if (!trimmed || /[\s\u0000-\u001f]/.test(trimmed)) return;
  const match = /^([a-z][a-z0-9+.-]{1,31}):\/\//i.exec(trimmed);
  if (!match) return;
  if (/^(http|https|file|ftp|ws|wss|javascript|data|vbscript|about|blob)$/i.test(match[1])) return;
  const link = document.createElement('a');
  link.href = trimmed;
  link.style.display = 'none';
  document.body.appendChild(link);
  try { link.click(); } finally { link.remove(); }
}

function closeReviewTab(fallbackMessage) {
  try { window.close(); } catch (_) {}
  if (!window.closed) {
    try { window.open('', '_self'); } catch (_) {}
    try { window.close(); } catch (_) {}
  }
  if (fallbackMessage) {
    setTimeout(() => showToast(fallbackMessage), 450);
  }
}

async function waitForExternalTransition(signal) {
  const deadline = Date.now() + 60000;
  while (!signal.aborted && Date.now() < deadline) {
    const remainingSec = Math.max(1, Math.min(15, Math.ceil((deadline - Date.now()) / 1000)));
    try {
      const st = await api(`/api/transition-status?wait=${remainingSec}`, undefined, signal);
      if (st?.completed) return true;
    } catch (e) {
      if (signal.aborted || e?.name === 'AbortError') return false;
      await new Promise(resolve => setTimeout(resolve, 250));
    }
  }
  return false;
}

function bind() {
  const narrow = matchMedia('(max-width: 850px)');
  const placeRating = () => {
    const rating = $('image-rating');
    const active = document.activeElement;
    if (narrow.matches) $('panes').after(rating);
    else $('image-feedback').prepend(rating);
    if (rating.contains(active)) active.focus({preventScroll: true});
  };
  placeRating();
  narrow.addEventListener('change', placeRating);

  $('fork-image').onclick = () => {
    $('image-style-name').value = '';
    $('image-fork-result').textContent = '';
    $('save-image-style').disabled = false;
    $('fork-image-dialog').showModal();
  };
  $('close-fork-image').onclick = () => $('fork-image-dialog').close();
  $('save-image-style').onclick = async () => {
    const item = items[current];
    const name = $('image-style-name').value.trim();
    if (!name) { fail(new Error('新しい絵柄の名前を入力してください。')); return; }
    $('save-image-style').disabled = true;
    try {
      const saved = await api(`/api/session/${item.session_id}/fork`, {
        style_id: 'style-' + crypto.randomUUID().slice(0, 8),
        name,
        run_id: item.run_id,
        save_intent: `User explicitly saved style from image ${numberText(item)}: ${name}`
      });
      $('image-fork-result').textContent = `「${saved.name}」を新しい絵柄として保存しました。絵柄一覧から使えます。`;
      showToast(`「${saved.name}」を保存しました`);
    } catch (e) {
      $('save-image-style').disabled = false;
      fail(e);
    }
  };

  $('fullscreen').onclick = enterFocus;
  $('exit-fullscreen').onclick = exitFocus;
  $('focus-prev').onclick = () => select(current - 1);
  $('focus-next').onclick = () => select(current + 1);
  if ($('toggle-filmstrip')) {
    $('toggle-filmstrip').onclick = () => {
      const hidden = $('focus-view').classList.toggle('filmstrip-hidden');
      $('toggle-filmstrip').textContent = hidden ? 'サムネイルを表示' : 'サムネイルを隠す';
      showChrome();
    };
  }
  $('focus-view').addEventListener('pointermove', showChrome);
  $('focus-view').addEventListener('pointerdown', showChrome);
  $('focus-view').addEventListener('wheel', showChrome, {passive: true});
  document.addEventListener('fullscreenchange', () => {
    if (nativeFullscreen && !document.fullscreenElement) closeFocus();
  });

  $('prev').onclick = () => select(current - 1);
  $('next').onclick = () => select(current + 1);

  verdictButtons().forEach(b => {
    b.onclick = () => setVerdict(b.dataset.verdict);
  });

  const onNoteInput = value => {
    const item = items[current];
    const n = String(item.number);
    draft.ratings[n] = {...rating(item), note: value};
    if ($('image-note').value !== value) $('image-note').value = value;
    if ($('focus-note') && $('focus-note').value !== value) $('focus-note').value = value;
    renderCards();
    markDirty();
  };
  $('image-note').oninput = () => onNoteInput($('image-note').value);
  if ($('focus-note')) {
    $('focus-note').oninput = () => onNoteInput($('focus-note').value);
    $('focus-note').onfocus = showChrome;
  }

  $('overall-note').oninput = () => {
    draft.overall_note = $('overall-note').value;
    markDirty();
  };

  $('compare').onchange = () => setCompare($('compare').value);
  if ($('focus-compare')) $('focus-compare').onchange = () => setCompare($('focus-compare').value);
  if ($('sync-compare')) {
    $('sync-compare').onchange = () => {
      if ($('sync-compare').checked && !$('right-pane').hidden) {
        savedCenter.right = {...savedCenter.left};
        setZoom('right', scales.left, null, true, true);
      }
    };
  }

  document.querySelectorAll('[data-zoom]').forEach(b => {
    b.onclick = () => setZoom(b.dataset.view, isNaN(Number(b.dataset.zoom)) ? b.dataset.zoom : Number(b.dataset.zoom));
  });

  const stagePairs = {left: 'right', right: 'left', focus: 'focus-right', 'focus-right': 'focus'};
  for (const side of ['left', 'right', 'focus', 'focus-right']) {
    const img = $(side + '-image');
    const stage = $(side + '-stage');
    if (!img || !stage) continue;
    img.onload = () => applySingleZoom(side, scales[side], null, true);
    img.onerror = () => fail(new Error('画像を読み込めませんでした。レビューの画像ファイルを確認してください。'));
    let drag = null;
    stage.onpointerdown = e => {
      if (e.button !== 0 || e.pointerType === 'touch' || stage.dataset.mode !== 'zoom') return;
      drag = {x: e.clientX, y: e.clientY, left: stage.scrollLeft, top: stage.scrollTop};
      isDraggingStage = true;
      stage.setPointerCapture(e.pointerId);
    };
    stage.onpointermove = e => {
      if (!drag) return;
      stage.scrollLeft = drag.left + drag.x - e.clientX;
      stage.scrollTop = drag.top + drag.y - e.clientY;
      savedCenter[side] = getStageCenter(stage);
      if (stagePairs[side]) syncScrollPosition(side, stagePairs[side]);
    };
    stage.onpointerup = stage.onpointercancel = () => {
      drag = null;
      isDraggingStage = false;
    };
    stage.addEventListener('scroll', () => {
      if (!syncingScroll && stage.dataset.mode === 'zoom') {
        savedCenter[side] = getStageCenter(stage);
        if (stagePairs[side]) syncScrollPosition(side, stagePairs[side]);
      }
    }, {passive: true});
    stage.addEventListener('wheel', e => {
      if (e.ctrlKey) {
        e.preventDefault();
        const targetSide = side === 'focus-right' ? 'focus' : side;
        setZoom(targetSide, e.deltaY < 0 ? '+' : '-', {clientX: e.clientX, clientY: e.clientY});
      }
    }, {passive: false});
  }

  window.addEventListener('resize', () => {
    for (const side of ['left', 'right', 'focus', 'focus-right']) {
      applySingleZoom(side, scales[side], null, true);
    }
  });

  const shortcutVerdicts = {'1': 'good', '2': 'neutral', '3': 'bad', '4': 'unsure'};
  document.addEventListener('keydown', e => {
    if ($('fork-image-dialog').open) return;
    if (e.key === 'Escape' && focused) { e.preventDefault(); exitFocus(); return; }
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || e.altKey || e.ctrlKey || e.metaKey) return;
    if (focused) showChrome();
    if (e.key === 'ArrowLeft') { e.preventDefault(); select(current - 1); return; }
    if (e.key === 'ArrowRight') { e.preventDefault(); select(current + 1); return; }
    if (e.key.toLowerCase() === 'f') {
      e.preventDefault();
      focused ? exitFocus() : enterFocus();
      return;
    }
    if (shortcutVerdicts[e.key]) {
      e.preventDefault();
      setVerdict(shortcutVerdicts[e.key]);
      return;
    }
    if (e.key === '0' && rateable(items[current])) {
      e.preventDefault();
      const item = items[current];
      const n = String(item.number);
      draft.ratings[n] = {...rating(item), verdict: ''};
      renderVerdicts();
      renderCards();
      markDirty();
    }
  });

  window.addEventListener('beforeunload', e => {
    if (generation !== savedGeneration) { e.preventDefault(); e.returnValue = ''; }
  });

  $('submit').onclick = submitFeedback;
  $('copy').onclick = () => copyPrompt(receiptPrompt());
  $('export').onclick = async e => {
    if (generation === savedGeneration) return;
    e.preventDefault();
    try {
      await persist();
      location.assign($('export').href);
    } catch (error) {
      fail(error);
    }
  };
}

async function submitFeedback() {
  const button = $('submit');
  button.disabled = true;
  try {
    if (offlineData) {
      const payload = feedbackPayload();
      if (!payload.overall_note.trim() && !Object.values(payload.ratings).some(r => r.verdict || r.note.trim())) {
        throw new Error('評価かメモを一つ以上入力してください。');
      }
      offlineReceipt = JSON.stringify(payload);
      saveOfflineDraft();
      renderReceipt();
      $('error').hidden = true;
      await copyPrompt(receiptPrompt());
      $('receipt').scrollIntoView({block: 'nearest'});
      return;
    }

    await persist(true);
    if (!local) return;
    const info = workspaceInfo;
    if (info?.review_submit_url) {
      // The desktop hook can move the browser to the background, so poll before launching it.
      if (transitionController) transitionController.abort();
      transitionController = new AbortController();
      const signal = transitionController.signal;
      const transition = waitForExternalTransition(signal);
      try { await navigator.clipboard?.writeText(receiptPrompt()); } catch (_) {}
      try { triggerExternalTransition(info.review_submit_url); } catch (_) {}
      transition.then(completed => {
        if (!signal.aborted && completed) closeReviewTab('評価を確定し、AI セッションに戻りました');
      });
    }
  } catch (error) {
    setSaveStatus('評価を確定できませんでした', 'error');
    fail(error);
  } finally {
    button.disabled = false;
  }
}

async function init() {
  initTheme();
  if (local) {
    document.querySelectorAll('[data-local-only]').forEach(element => { element.hidden = false; });
    api('/api/info').then(info => { workspaceInfo = info; }).catch(() => {});
  }
  if (!reviewId) {
    $('landing').hidden = false;
    const reviews = await api('/api/reviews');
    for (const item of reviews) {
      const a = document.createElement('a');
      a.className = 'review-card-link';
      a.href = '/reviews?review=' + encodeURIComponent(item.review_id);
      a.onclick = e => {
        if (!e.ctrlKey && !e.metaKey && !e.shiftKey && e.button === 0) {
          e.preventDefault();
          location.replace(a.href);
        }
      };
      const infoDiv = document.createElement('div');
      const titleStrong = document.createElement('strong');
      titleStrong.textContent = item.title;
      const metaDiv = document.createElement('div');
      metaDiv.className = 'review-card-meta';
      const itemCount = item.item_count ?? 0;
      const candCount = item.candidate_count ?? itemCount;
      const ratedCount = item.rated_count ?? 0;
      metaDiv.textContent = `${new Date(item.created_at).toLocaleString('ja-JP')} · 全${itemCount}枚（候補${candCount}枚）`;
      const track = document.createElement('div');
      track.className = 'review-progress-track';
      const bar = document.createElement('div');
      bar.className = 'review-progress-bar';
      bar.style.width = Math.min(100, Math.round((ratedCount / Math.max(1, candCount)) * 100)) + '%';
      track.append(bar);
      infoDiv.append(titleStrong, metaDiv, track);

      const badge = document.createElement('span');
      if (item.submitted) {
        badge.className = 'review-badge submitted';
        badge.textContent = `確定済み (${ratedCount}/${candCount})`;
      } else if (ratedCount > 0) {
        badge.className = 'review-badge progress';
        badge.textContent = `評価中 (${ratedCount}/${candCount})`;
      } else {
        badge.className = 'review-badge';
        badge.textContent = `未評価 (0/${candCount})`;
      }
      a.append(infoDiv, badge);
      $('review-list').append(a);
    }
    if (!reviews.length) $('review-list').textContent = 'まだレビューがありません。AI が review create で今回見る画像をまとめます。';
    return;
  }
  const path = '/api/review/' + encodeURIComponent(reviewId);
  review = offlineData ? offlineData.review : await api(path);
  draft = review.draft;
  $('title').textContent = review.title;
  document.title = review.title + ' · 画像レビュー';
  items = review.items.filter(rateable);
  if (!items.length) {
    items = review.items;
    $('rail-title').textContent = '参考画像';
  }
  if (!items.length) throw new Error('このレビューには表示できる画像がありません。');
  if (offlineData) {
    offlineStorageKey = `stylefork-offline:${reviewId}:${draft.revision}`;
    setSaveStatus('オフライン');
    try {
      const saved = JSON.parse(localStorage.getItem(offlineStorageKey));
      if (saved?.draft?.revision === draft.revision) {
        draft = saved.draft;
        offlineReceipt = saved.receipt ?? null;
        setSaveStatus('この端末の下書きを表示');
      }
    } catch (_) {}
  } else {
    $('export').href = accessUrl(path + '/export');
    $('export').hidden = false;
    setSaveStatus(review.submitted ? '前回の評価を表示' : '下書きは自動保存');
  }
  $('workspace').hidden = false;
  $('prev').disabled = $('next').disabled = $('focus-prev').disabled = $('focus-next').disabled = items.length < 2;
  $('overall-note').value = draft.overall_note;
  bind();
  select(0);
  renderReceipt();
}
init().catch(fail).finally(() => { $('loading').hidden = true; });
