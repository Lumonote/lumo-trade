/* Show the evidence basis beside historical scoring statistics. */
(function () {
  'use strict';
  if (typeof renderScoringHealth !== 'function') return;
  const render = renderScoringHealth;
  renderScoringHealth = function (payload) {
    render(payload);
    const host = document.getElementById('scoringHealthBody');
    if (!host || !payload) return;
    const note = document.createElement('div');
    note.className = 'notice status';
    note.setAttribute('data-scoring-evidence', '');
    const methodology = payload.methodology || {};
    const coverage = payload.outcome_coverage || {};
    const warnings = payload.warnings || {};
    const parts = ['按下一入场日取最后完整报告；缺失收益不计为零。'];
    if (warnings.archived_returns_unverified) {
      parts.push('包含价格口径未核验的历史记录，不能据此认定策略已验证。');
    }
    const description = typeof methodology === 'string' ? methodology : methodology.mean_kind;
    if (description) parts.push(description);
    if (Number.isFinite(coverage.selected_rows)) {
      parts.push('可观察收益 ' + (coverage.available_marks || 0) + '/' + coverage.selected_rows + '；缺失 ' + (coverage.missing_marks || 0) + '。');
    }
    parts.push('收益为历史价格估值变化；涨跌停、停牌等成交证据不足时，不代表可实现交易收益。');
    note.textContent = parts.join(' ');
    host.prepend(note);
  };
}());
