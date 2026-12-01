// 成品预览：把即将书写的笔画以“真实墨水笔迹”画在模板纸上，可下载 PNG（笔记模式 / 表格模式共用）
// FINAL.show({paper:[W,H], image:'/templates/xx.jpg'|null, strokes:[[[x,y],...],...]  // 纸面坐标 mm
//             name:'文件名前缀'})
(function () {
  const INKS = { '黑色中性笔': '#15171c', '蓝黑': '#1c2350', '蓝色': '#1d3fb0', '红色': '#b3172b' };
  let opt = null, box = null;
  function css() {
    const s = document.createElement('style');
    s.textContent = `#finalBox{position:fixed;inset:0;z-index:100;background:rgba(20,22,28,.72);display:flex;flex-direction:column;align-items:center;padding:14px;gap:10px}
    #finalBox .bar2{display:flex;gap:8px;align-items:center;flex-wrap:wrap;background:var(--card);color:var(--fg);padding:8px 12px;border-radius:10px}
    #finalBox .wrapc{flex:1;min-height:0;overflow:auto;max-width:100%}
    #finalBox canvas{display:block;max-height:calc(100vh - 110px);max-width:100%;height:auto;box-shadow:0 6px 30px rgba(0,0,0,.45)}`;
    document.head.appendChild(s);
  }
  function hash(n) { const x = Math.sin(n * 127.1) * 43758.5453; return x - Math.floor(x); }
  function noise1(t, seed) { const i = Math.floor(t), f = t - i, u = f * f * (3 - 2 * f); return hash(i + seed) * (1 - u) + hash(i + 1 + seed) * u; }
  async function render() {
    const S = +box.querySelector('#fn_res').value;           // 像素/mm
    const [W, H] = opt.paper, cv = box.querySelector('canvas'), g = cv.getContext('2d');
    cv.width = Math.round(W * S); cv.height = Math.round(H * S);
    if (opt.image) {
      const img = new Image(); img.src = opt.image;
      await img.decode().catch(() => { });
      g.drawImage(img, 0, 0, cv.width, cv.height);
    } else {                                                   // 白纸 + 轻微纸纹
      g.fillStyle = '#fbfaf6'; g.fillRect(0, 0, cv.width, cv.height);
      const id = g.getImageData(0, 0, cv.width, cv.height), d = id.data;
      for (let i = 0; i < d.length; i += 4) { const n = (Math.random() - .5) * 7; d[i] += n; d[i + 1] += n; d[i + 2] += n; }
      g.putImageData(id, 0, 0);
    }
    const ink = box.querySelector('#fn_ink').value, pw = +box.querySelector('#fn_w').value;
    g.globalCompositeOperation = 'multiply';
    g.strokeStyle = ink; g.lineCap = 'round'; g.lineJoin = 'round';
    let seed = 1;
    for (const st of opt.strokes) {
      seed += 7.3; let t = 0;
      g.globalAlpha = 0.86 + 0.12 * hash(seed);
      if (st.length < 2 || (st.length === 2 && st[0][0] === st[1][0] && st[0][1] === st[1][1])) {
        g.beginPath(); g.arc(st[0][0] * S, st[0][1] * S, pw * S * 0.55, 0, 7); g.fillStyle = ink; g.fill(); continue;
      }
      for (let i = 1; i < st.length; i++) {
        const [x0, y0] = st[i - 1], [x1, y1] = st[i];
        t += Math.hypot(x1 - x0, y1 - y0);
        const press = 0.82 + 0.36 * noise1(t / 3, seed);       // 笔压起伏
        const head = Math.min(1, 0.6 + t / 1.2);               // 起笔略细
        g.lineWidth = Math.max(0.6, pw * S * press * head);
        g.beginPath(); g.moveTo(x0 * S, y0 * S); g.lineTo(x1 * S, y1 * S); g.stroke();
      }
    }
    g.globalAlpha = 1; g.globalCompositeOperation = 'source-over';
  }
  function close() { box.remove(); box = null; }
  function download() {
    const a = document.createElement('a');
    a.download = `${opt.name || '成品预览'}_${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '')}.png`;
    a.href = box.querySelector('canvas').toDataURL('image/png'); a.click();
  }
  window.FINAL = {
    async show(o) {
      opt = o; if (!document.getElementById('finalCss')) { css(); const m = document.createElement('i'); m.id = 'finalCss'; m.hidden = true; document.body.appendChild(m); }
      if (box) close();
      box = document.createElement('div'); box.id = 'finalBox';
      box.innerHTML = `<div class="bar2"><b>成品预览</b>
        笔 <select id="fn_ink">${Object.entries(INKS).map(([k, v]) => `<option value="${v}">${k}</option>`).join('')}</select>
        笔宽 <select id="fn_w"><option value="0.38">0.38mm</option><option value="0.5" selected>0.5mm</option><option value="0.7">0.7mm</option></select>
        清晰度 <select id="fn_res"><option value="6">普通</option><option value="10" selected>高清</option><option value="16">超清</option></select>
        <button class="primary" id="fn_dl">下载 PNG</button><button id="fn_x">关闭</button>
        <span class="hint">共 ${o.strokes.length} 笔</span></div><div class="wrapc"><canvas></canvas></div>`;
      document.body.appendChild(box);
      try { const s = JSON.parse(localStorage.getItem('final_opt') || '{}'); for (const k of ['fn_ink', 'fn_w', 'fn_res']) if (s[k]) box.querySelector('#' + k).value = s[k]; } catch (e) { }
      box.querySelectorAll('select').forEach(el => el.onchange = () => {
        try { localStorage.setItem('final_opt', JSON.stringify(Object.fromEntries(['fn_ink', 'fn_w', 'fn_res'].map(k => [k, box.querySelector('#' + k).value])))); } catch (e) { }
        render();
      });
      box.querySelector('#fn_dl').onclick = download; box.querySelector('#fn_x').onclick = close;
      box.addEventListener('click', e => { if (e.target === box) close(); });
      document.addEventListener('keydown', function esc(e) { if (e.key === 'Escape' && box) { close(); document.removeEventListener('keydown', esc); } });
      await render();
    },
    render: () => render()
  };
})();
