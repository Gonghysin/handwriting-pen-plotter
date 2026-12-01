// 所有页面共用的顶部导航：页面切换、连接状态、坐标、书写进度、对点按钮、急停
(function () {
  const pages = [['/device', '设备与对点'], ['/note', '笔记模式'], ['/table', '表格模式'], ['/tpl', '纸张模板']];
  const here = location.pathname === '/' ? '/device' : location.pathname;
  const h = document.createElement('header');
  h.className = 'nav';
  h.innerHTML = `<b class="brand">✍️ 写字机</b>
    <nav>${pages.map(([u, t]) => `<a href="${u}" class="${here === u ? 'on' : ''}">${t}</a>`).join('')}</nav>
    <span class="sp"></span>
    <span class="pill"><i class="dot" id="nv_dot"></i><span id="nv_conn">…</span></span>
    <span class="pill" id="nv_pos">X - · Y - · Z -</span>
    <span class="pill" id="nv_job" hidden></span>
    <span id="nv_res" hidden><button class="primary" onclick="NAV.resumeJob()" id="nv_resbtn">⏯ 断点续写</button><button onclick="NAV.discard()" title="放弃这个断点">✕</button></span>
    <span class="grp" title="对点设原点：释放 → 手推笔尖到定位点 → 锁定">
      <button onclick="NAV.act('release','释放电机（抬笔后断电，可手推）')">① 释放电机</button>
      <button onclick="NAV.lock()">② 锁定设原点</button>
      <button onclick="NAV.act('dot','落笔点一下（检查对位）')">③ 点一下</button>
    </span>
    <button onclick="NAV.abort()" title="停止书写、清空进度、抬笔回原点">终止</button>
    <button class="stop" onclick="NAV.stop()" title="立刻停下并抬笔（不回原点）">急停</button>`;
  document.body.prepend(h);
  const $ = id => document.getElementById(id);

  window.NAV = {
    state: null, subs: [],
    on(f) { this.subs.push(f); if (this.state) f(this.state); },
    async post(u, b) {
      const r = await fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) });
      const j = await r.json(); if (!j.ok && j.error) alert(j.error); this.poll(); return j;
    },
    act(action, label) { return this.post('/api/action', { action, label }); },
    lock() { if (confirm('笔尖已对准纸上的定位点？锁定电机并把这里设为原点 (X0 Y0 Z0)。')) this.act('lock_origin', '锁定电机并把当前位置设为原点 X0 Y0 Z0'); },
    async stop() { await fetch('/api/stop', { method: 'POST', body: '{}' }); this.poll(); },
    fmt(s) { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), ss = s % 60;
      return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(ss).padStart(2, '0'); },
    jobText(j) {   // “书写中 1040/4098（25%）· 已用 3:12 · 剩余约 9:40”
      if (!j || !j.file) return '';
      const pct = j.n ? Math.floor(100 * j.i / j.n) : 0;
      let t = `${j.msg}${j.paused ? '（已暂停）' : ''} ${j.i}/${j.n}（${pct}%）`;
      if (j.running && j.eta != null) t += ` · 已用 ${this.fmt(j.elapsed)} · 剩余约 ${this.fmt(j.eta)}`;
      return t;
    },
    async resumeJob() {
      const r = this.state && this.state.job.resume; if (!r) return;
      if (!confirm(`从断点继续书写 ${r.file}（已完成约 ${r.pct}%）？\n会从断点所在笔画的开头接着写（附近几笔可能重描一遍）。\n请确认纸没有移动、原点没有改过。`)) return;
      const j = await this.post('/api/resume_job', {}); if (j.ok) alert(`已从第 ${j.from}/${j.n} 行继续书写`);
    },
    async discard() { if (confirm('放弃这个断点？（之后无法续写）')) await this.post('/api/discard_resume'); },
    async abort() { if (confirm('终止书写：停止、清空进度、抬笔并回到原点？')) { await this.post('/api/abort'); } },
    async poll() {
      try {
        const s = await (await fetch('/api/state' + (window.LIVE_MODE && document.visibilityState === 'visible' ? '?live=' + window.LIVE_MODE : ''))).json(); this.state = s;
        $('nv_dot').classList.toggle('on', s.connected);
        $('nv_conn').textContent = s.connected ? (s.status || '已连接') : '未连接';
        const p = s.pos || [];
        $('nv_pos').textContent = p.length ? `X ${p[0].toFixed(1)} · Y ${p[1].toFixed(1)} · Z ${p[2].toFixed(1)}` : 'X - · Y - · Z -';
        const j = s.job, jb = $('nv_job');
        jb.hidden = !j.file;
        if (j.file) jb.textContent = `${j.msg}${j.paused ? '（暂停）' : ''} ${j.n ? Math.floor(100 * j.i / j.n) : 0}%` + (j.running && j.eta != null ? ` · 剩 ${this.fmt(j.eta)}` : '');
        const rs = $('nv_res'); rs.hidden = !(j.resume && !j.running);
        if (j.resume) $('nv_resbtn').textContent = `⏯ 断点续写 ${j.resume.pct}%`;
        for (const f of this.subs) try { f(s); } catch (e) { }
      } catch (e) { $('nv_conn').textContent = '后台未运行'; $('nv_dot').classList.remove('on'); }
    }
  };
  setInterval(() => NAV.poll(), 600); NAV.poll();
})();
