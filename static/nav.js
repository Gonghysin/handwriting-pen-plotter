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
    async abort() { if (confirm('终止书写：停止、清空进度、抬笔并回到原点？')) { await this.post('/api/abort'); } },
    async poll() {
      try {
        const s = await (await fetch('/api/state')).json(); this.state = s;
        $('nv_dot').classList.toggle('on', s.connected);
        $('nv_conn').textContent = s.connected ? (s.status || '已连接') : '未连接';
        const p = s.pos || [];
        $('nv_pos').textContent = p.length ? `X ${p[0].toFixed(1)} · Y ${p[1].toFixed(1)} · Z ${p[2].toFixed(1)}` : 'X - · Y - · Z -';
        const j = s.job, jb = $('nv_job');
        jb.hidden = !j.file;
        if (j.file) jb.textContent = `${j.msg}${j.paused ? '（暂停）' : ''} ${j.n ? Math.round(100 * j.i / j.n) : 0}%`;
        for (const f of this.subs) try { f(s); } catch (e) { }
      } catch (e) { $('nv_conn').textContent = '后台未运行'; $('nv_dot').classList.remove('on'); }
    }
  };
  setInterval(() => NAV.poll(), 600); NAV.poll();
})();
