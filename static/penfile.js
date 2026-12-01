// .penplot.json 排版文件：导出到电脑 / 从电脑导入 / 跨页面交接（笔记模式 <-> 表格模式）
// 格式说明见 AGENTS.md 与 docs/penplot.schema.json
window.PENFILE = {
  EXT: '.penplot.json',
  download(name, doc) {
    const b = new Blob([JSON.stringify(doc, null, 1)], { type: 'application/json' });
    const a = document.createElement('a'); a.href = URL.createObjectURL(b);
    a.download = (name || '未命名').replace(/\.penplot\.json$|\.json$/, '') + this.EXT; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  },
  pick() {   // -> Promise<{name, doc}>
    return new Promise((ok, no) => {
      const i = document.createElement('input'); i.type = 'file'; i.accept = '.json,application/json';
      i.onchange = async () => {
        const f = i.files[0]; if (!f) return no('cancel');
        try { ok({ name: f.name.replace(/\.penplot\.json$|\.json$/, ''), doc: JSON.parse(await f.text()) }); }
        catch (e) { alert('文件不是有效的 JSON：' + e.message); no(e); }
      };
      i.click();
    });
  },
  mode(doc) { return doc && doc.format === 'penplot' ? doc.mode : (doc && doc.elements ? 'table' : 'note'); },
  handoff(name, doc) {   // 交给另一个模式的页面打开
    const m = this.mode(doc);
    try { localStorage.setItem('penplot_handoff', JSON.stringify({ name, doc })); } catch (e) { return alert('文件太大，无法跨页面打开'); }
    location.href = m === 'note' ? '/note?handoff=1' : '/table?handoff=1';
  },
  takeHandoff() {
    try { const s = JSON.parse(localStorage.getItem('penplot_handoff') || 'null'); localStorage.removeItem('penplot_handoff'); return s; }
    catch (e) { return null; }
  },
};
