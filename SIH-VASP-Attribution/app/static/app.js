const $ = (sel) => document.querySelector(sel);
let latestResult;

// ── Preset wallet buttons ────────────────────────────────────────────────
document.querySelectorAll('.preset').forEach(btn => {
  btn.addEventListener('click', () => {
    $('#address').value = btn.dataset.addr;
    $('#analysis-form').dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
  });
});

// ── Hop badge labels ─────────────────────────────────────────────────────
function hopBadge(hop) {
  if (hop === 0) return '<span class="hop-badge hop-direct">Direct</span>';
  if (hop === 1) return '<span class="hop-badge hop-1">1-hop</span>';
  return '<span class="hop-badge hop-2">2-hop</span>';
}

// ── Render result ────────────────────────────────────────────────────────
function showResult(data) {
  latestResult = data;

  const attributed = data.is_attributed;
  $('#vasp-name').textContent = data.vasp_name;
  $('#vasp-category').textContent = data.vasp_category;
  $('#confidence').textContent = `${data.confidence}/100`;
  $('#meter').style.width = `${data.confidence}%`;
  $('#meter').style.background = data.confidence >= 70 ? '#0d7862' : '#f2b929';
  $('#verdict').innerHTML = data.verdict.replace(/\n/g, '<br>');

  const pill = $('#attribution-pill');
  pill.textContent = attributed ? 'Probable association · Analyst review required' : 'Insufficient evidence';
  pill.className = 'pill ' + (attributed ? 'pill-attributed' : 'pill-unknown');

  $('#risk-score').textContent = data.risk_score;
  $('#risk-label').textContent = `${data.risk_label} exposure`;

  // Evidence signals
  $('#evidence').innerHTML = (data.evidence || []).map(item => `
    <div class="evidence">
      <span class="weight ${item.weight === 0 ? 'weight-zero' : ''}">
        ${item.weight > 0 ? '+' + item.weight : '0'}
      </span>
      <div><b>${item.title}</b><p>${item.description}</p></div>
    </div>`).join('');

  // Graph path breakdown
  const paths = data.paths || [];
  if (paths.length) {
    $('#paths-panel').classList.remove('hidden');
    $('#paths').innerHTML = paths.map(p => `
      <div class="path-row">
        ${hopBadge(p.hop_count)}
        <div class="path-detail">
          <b>${p.vasp}</b> · ${p.vasp_role}
          <span class="path-addr">${p.vasp_address.slice(0,14)}…</span>
          <a class="path-via" href="${p.source_url}" target="_blank" rel="noopener">public label source</a>
          ${p.intermediary ? `<span class="path-via">via ${p.intermediary.slice(0,12)}…</span>` : ''}
        </div>
        <span class="path-score">+${p.final_score.toFixed(0)}</span>
        <span class="path-eth">${p.value_eth.toFixed(4)} ETH</span>
      </div>`).join('');
  } else {
    $('#paths-panel').classList.add('hidden');
  }

  // Candidate bar chart
  const maxScore = Math.max(...(data.candidates || []).map(c => c.score), 1);
  $('#candidates').innerHTML = (data.candidates || []).map(item => `
    <div class="candidate">
      <div class="cand-label"><b>${item.name}</b><span> · ${item.category}</span></div>
      <div class="cand-bar-wrap">
        <div class="cand-bar" style="width:${(item.score / maxScore * 100).toFixed(0)}%"></div>
        <b class="cand-score">${item.score}</b>
      </div>
    </div>`).join('');

  $('#tags').innerHTML = (data.tags || []).map(t => `<span>${t}</span>`).join('');
  $('#graph').src = data.graph_url;
  $('#results').classList.remove('hidden');
  $('#results').scrollIntoView({ behavior: 'smooth' });
}

// ── Analysis form submit ─────────────────────────────────────────────────
$('#analysis-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  $('#results').classList.add('hidden');
  $('#loading').classList.remove('hidden');
  try {
    const response = await fetch('/api/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ address: $('#address').value.trim(), network: 'Ethereum' }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Unable to analyze wallet');
    showResult(data);
  } catch (error) {
    alert('Error: ' + error.message);
  } finally {
    $('#loading').classList.add('hidden');
  }
});

// ── Export case brief ────────────────────────────────────────────────────
$('#export').addEventListener('click', () => {
  if (!latestResult) return;
  const d = latestResult;
  const paths = (d.paths || []).map((p, i) =>
    `  ${i+1}. ${['Direct','1-hop','2-hop'][p.hop_count] || p.hop_count+'-hop'}: → ${p.vasp_address} (${p.vasp} ${p.vasp_role}) · +${p.final_score.toFixed(0)} pts · ${p.value_eth.toFixed(4)} ETH`
  ).join('\n');
  const text = [
    'TRACELINK CASE BRIEF',
    '====================',
    '',
    `Address   : ${d.address}`,
    `Network   : ${d.network}`,
    `Probable VASP : ${d.vasp_name}`,
    `Confidence    : ${d.confidence}/100`,
    `Risk      : ${d.risk_label} (${d.risk_score})`,
    '',
    d.verdict,
    '',
    paths ? `Graph Paths:\n${paths}` : '',
    '',
    `DISCLAIMER: ${d.disclaimer}`,
  ].join('\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
  link.download = `vasp-case-brief-${d.address.slice(0,10)}.txt`;
  link.click();
  URL.revokeObjectURL(link.href);
});

// ── Evaluation modal ─────────────────────────────────────────────────────
$('#eval-btn').addEventListener('click', async () => {
  $('#eval-modal').classList.remove('hidden');
  $('#eval-loading').classList.remove('hidden');
  $('#eval-content').classList.add('hidden');
  try {
    const resp = await fetch('/api/evaluate');
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || 'Evaluation failed');

    $('#eval-metrics').innerHTML = [
      { label: 'Precision', value: (data.precision * 100).toFixed(1) + '%' },
      { label: 'Recall', value: (data.recall * 100).toFixed(1) + '%' },
      { label: 'Top-3 Accuracy', value: (data.top3_accuracy * 100).toFixed(1) + '%' },
      { label: 'FPR', value: (data.fpr * 100).toFixed(1) + '%' },
      { label: 'Test cases', value: data.test_cases },
    ].map(m => `<div class="eval-metric"><span>${m.label}</span><strong>${m.value}</strong></div>`).join('');

    const rows = (data.results || []).map(r => `
      <tr class="${r.correct ? 'tr-correct' : 'tr-wrong'}">
        <td title="${r.address}">${r.address.slice(0,16)}…</td>
        <td>${r.expected}</td>
        <td>${r.predicted}</td>
        <td>${r.confidence}</td>
        <td>${r.top3.join(', ')}</td>
        <td>${r.category}</td>
      </tr>`).join('');
    $('#eval-table').innerHTML = `
      <table class="eval-table">
        <thead><tr>
          <th>Address</th><th>Expected</th><th>Predicted</th>
          <th>Conf</th><th>Top-3</th><th>Category</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>`;

    $('#eval-loading').classList.add('hidden');
    $('#eval-content').classList.remove('hidden');
  } catch (err) {
    $('#eval-loading').textContent = 'Error: ' + err.message;
  }
});

$('#eval-close').addEventListener('click', () => {
  $('#eval-modal').classList.add('hidden');
});
