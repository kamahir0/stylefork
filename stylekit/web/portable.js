
/* The ordinary review UI uses this transport only in an exported HTML file. */
window.styleforkPortable = (() => {
  const byId = id => document.getElementById(id);
  const source = JSON.parse(byId('portable-review-data').textContent);
  const {schema, review_id, fingerprint, revision, title, items} = source;
  const key = 'stylefork-portable:' + review_id + ':' + fingerprint + ':' + revision;
  const clone = value => JSON.parse(JSON.stringify(value));
  let draft = {revision, ratings: source.ratings, overall_note: source.overall_note};
  let submitted = null;
  let storageOK = false;
  try {
    localStorage.setItem(key + ':probe', '1');
    localStorage.removeItem(key + ':probe');
    storageOK = true;
    const state = JSON.parse(localStorage.getItem(key));
    if (state?.draft?.revision === revision) {
      draft = state.draft;
      submitted = state.submitted;
    }
  } catch (_) {}
  const feedback = () => ({
    schema, review_id, fingerprint, revision, overall_note: submitted.overall_note,
    ratings: Object.fromEntries(submitted.items.filter(i => i.verdict || i.note.trim())
      .map(i => [String(i.number), {verdict:i.verdict, note:i.note}]))
  });
  const json = () => JSON.stringify(feedback(), null, 2);
  const text = () => 'StyleForkのレビュー「' + review_id + '」の評価です。下のJSONをUTF-8ファイルに保存し、元のワークスペースで '
    + 'python .agents/stylefork.py review import-feedback --file <評価ファイル> で取り込んでください。'
    + '評価を分析し、次の生成は明示的に求められた場合だけ行ってください。\n\nSTYLEFORK_PORTABLE_REVIEW_JSON:\n' + json();

  return {
    reviewId: review_id,
    api(path, data) {
      if (path === '/api/info') return {};
      const reviewPath = '/api/review/' + encodeURIComponent(review_id);
      if (path === reviewPath && data === undefined) return {review_id, title, items, draft:clone(draft), submitted:clone(submitted)};
      if (data && [reviewPath + '/draft', reviewPath + '/submit'].includes(path)) {
        const submit = path.endsWith('/submit');
        if (submit && !data.overall_note.trim() && !Object.values(data.ratings).some(r => r.verdict || r.note.trim())) {
          throw new Error('評価かメモを一つ以上入力してください。');
        }
        draft = clone(data);
        if (submit) {
          submitted = {submitted_at:new Date().toISOString(), overall_note:draft.overall_note,
            items:items.map(({number}) => ({number, verdict:'', note:'', ...draft.ratings[number]}))};
        }
        try {
          localStorage.setItem(key, JSON.stringify({draft, submitted}));
          storageOK = true;
        } catch (_) { storageOK = false; }
        return {draft:clone(draft), submitted:clone(submitted)};
      }
      throw new Error('この操作にはPCのローカル版が必要です。');
    },
    setup() {
      document.querySelectorAll('.header-actions a').forEach(a => { a.hidden = true; a.removeAttribute('href'); });
      document.querySelector('.eyebrow').textContent = 'LOCAL IMAGE REVIEW · OFFLINE';
      byId('add').hidden = true;
      byId('hypothesis').closest('details').hidden = true;
      byId('review-save-help').textContent = '「評価を確定」で引き継ぎ文を準備します。このHTMLからPCへは自動送信されません。';
      byId('download-feedback').onclick = () => {
        const url = URL.createObjectURL(new Blob([json()], {type:'application/json'}));
        const a = document.createElement('a');
        a.href = url;
        a.download = review_id + '-feedback.json';
        document.body.append(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      };
    },
    status(set, submit = false) {
      if (submit) set('引き継ぎ待ち（PC未反映）', 'saved');
      else if (storageOK) set('端末内に下書き保存', 'saved');
      else set('下書きを端末に保存できません', 'dirty');
    },
    receipt(_receipt, dirty) {
      byId('receipt-text').textContent = dirty
        ? '未反映の編集があります。「評価を再確定」を押してください。'
        : '引き継ぎ文をコピーするか、評価JSONを保存してください。PCにはまだ反映されていません。';
      byId('submit-label').textContent = dirty ? '評価を再確定' : '評価を確定';
      byId('review-receipt-help').hidden = true;
      byId('copy').disabled = byId('download-feedback').disabled = dirty;
      byId('copy-label').textContent = 'AI に渡す一文をコピー';
      byId('handoff-text').value = dirty ? '' : text();
    },
    present() {
      byId('receipt').scrollIntoView({block:'nearest'});
    },
    async copy(toast) {
      try {
        await navigator.clipboard.writeText(text());
        byId('copy-label').textContent = 'コピーしました';
        toast('AI への依頼文をコピーしました');
      } catch (_) {
        const field = byId('handoff-text');
        field.focus();
        field.select();
        field.setSelectionRange(0, field.value.length);
        toast('自動コピーできません。選択した文章をコピーしてください。');
      }
    }
  };
})();
