// 字体变形面板（笔记模式 / 表格模式共用）：每个字在范围内随机取值
const DEFORM_DEFAULT = { size: [95, 100], spacing: [99, 100], tilt: [-1, 1], vstretch: [95, 100], hstretch: [95, 100] };
const DEFORM_NONE = { size: [100, 100], spacing: [100, 100], tilt: [0, 0], vstretch: [100, 100], hstretch: [100, 100] };
const DEFORM_ROWS = [['size', '随机大小', '%', 1], ['spacing', '随机间距', '%', 1], ['tilt', '随机倾斜', '°', 0.5],
                     ['vstretch', '随机垂直拉伸', '%', 1], ['hstretch', '随机水平拉伸', '%', 1]];
function loadDeform() { try { return { ...DEFORM_DEFAULT, ...JSON.parse(localStorage.getItem('deform') || '{}') }; } catch (e) { return { ...DEFORM_DEFAULT }; } }
function mountDeform(el, onChange) {
  let d = loadDeform();
  function render() {
    el.innerHTML = DEFORM_ROWS.map(([k, lab, u, st]) =>
      `<div class="row"><label class="k" style="min-width:86px">${lab}（${u}）</label>
        <input type="number" step="${st}" data-k="${k}" data-i="0" style="width:56px" value="${d[k][0]}"> ~
        <input type="number" step="${st}" data-k="${k}" data-i="1" style="width:56px" value="${d[k][1]}"></div>`).join('') +
      `<div class="row"><button type="button" data-a="rec">推荐设置</button><button type="button" data-a="none">重置（不变形）</button></div>`;
  }
  render();
  el.addEventListener('input', e => {
    const t = e.target; if (!t.dataset.k) return;
    d[t.dataset.k][+t.dataset.i] = parseFloat(t.value) || 0; save();
  });
  el.addEventListener('click', e => {
    const a = e.target.dataset && e.target.dataset.a; if (!a) return;
    d = JSON.parse(JSON.stringify(a === 'rec' ? DEFORM_DEFAULT : DEFORM_NONE)); render(); save();
  });
  function save() { try { localStorage.setItem('deform', JSON.stringify(d)); } catch (e) { } onChange && onChange(d); }
  return { get: () => JSON.parse(JSON.stringify(d)),
           set: v => { if (!v) return; d = { ...DEFORM_DEFAULT, ...JSON.parse(JSON.stringify(v)) }; render(); save(); } };
}
