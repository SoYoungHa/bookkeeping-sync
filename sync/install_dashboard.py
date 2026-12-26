"""Enable auto-refresh for both existing local dashboards. Idempotent."""
from pathlib import Path
import shutil

HOOK = """
    // Android peer updates. Never refresh over open editors or a pending undo.
    let checkingPeer = false;
    function peerIdle() {
      return !document.hidden && summaryData && !editingEntryId && !editingAccountName &&
        !editingAccountBalanceName && !editingCategoryKey && !addingKeywordKey &&
        !pendingDelete && !pendingCategoryDelete && !pendingAccountDelete && !pendingDebtDelete &&
        $('quickForm').classList.contains('hidden') && $('confirm').classList.contains('hidden') &&
        $('settings').classList.contains('hidden') && !document.querySelector('dialog[open]') &&
        !document.activeElement?.matches('input,textarea,select,[contenteditable=true]');
    }
    async function checkPeer() {
      if (checkingPeer || !peerIdle()) return;
      checkingPeer = true;
      try {
        const fresh = await api('/api/entries-all');
        if (peerIdle() && JSON.stringify(fresh) !== JSON.stringify(entries)) await refresh();
      } catch (_) { /* The original dashboard can be stopped at any time. */ }
      finally { checkingPeer = false; }
    }
    setInterval(checkPeer, 20000);
    document.addEventListener('visibilitychange', checkPeer);
"""
PRE = """          const previous = entries.find(item => Number(item.id) === id);
          const current = (await api('/api/entries-all')).find(item => Number(item.id) === id);
          if (!current || JSON.stringify(previous) !== JSON.stringify(current)) {
            alert('这笔账在其他设备已更新或删除。请先复制要保留的内容，刷新后再修改。');
            return;
          }
"""

def install():
    for base in ('.codex/skills', '.gemini/config/skills'):
        folder=Path.home()/base/'bookkeeping/scripts/bookkeeping_app/static'
        js=folder/'dashboard.js'
        html=folder/'index.html'
        if not js.exists():continue
        body=js.read_text('utf8')
        page=html.read_text('utf8')
        if 'function checkPeer()' in body:continue
        needle="          await api('/api/entry-update', {"
        end="    refresh().catch(err => $('status').textContent = err.message);"
        assert body.count(needle)==1 and body.count(end)==1 and 'dashboard.js?v=' in page
        for f in (js,html):
            bak=folder/(f.name+'.pre-android')
            if not bak.exists():shutil.copyfile(f,bak)
        import re
        js.write_text(body.replace(needle,PRE+needle).replace(end,HOOK+end),encoding='utf8')
        html.write_text(re.sub(r'dashboard.js\?v=[^"]+', 'dashboard.js?v=20261226-android', page),encoding='utf8')

if __name__=='__main__':
    install()
