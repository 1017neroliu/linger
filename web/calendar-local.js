// 仅发送用户主动选择的文件内容。断开时清除快照，不读取原文件路径。
(() => {
  const file = $('#calendarFile'), status = $('#calendarState');
  let version = 0;
  async function update(clear) {
    const ticket = ++version, selected = file.files[0];
    file.value = '';
    status.textContent = clear ? '正在断开…' : '正在读取…';
    try {
      if (!clear && (!selected || selected.size > 2000000)) throw Error('请选择小于 2 MB 的 ICS 文件。');
      const content = clear ? '' : await selected.text();
      if (ticket !== version) return;
      const result = await api(clear ? 'calendar/disconnect' : 'calendar', clear ? {} : {content});
      if (ticket === version) status.textContent = result.coverage;
    } catch (err) {
      if (ticket === version) status.textContent = `未更新，所选日历安排未知。${err.message}`;
    } finally {
      await daily.sync().catch(warn);
    }
  }
  file.onchange = () => { if (file.files.length) update(false); };
  $('#calendarDisconnect').onclick = () => update(true);
  api('calendar').then(r => { if (!version) status.textContent = r.coverage; }).catch(() => {
    if (!version) status.textContent = '连接失败，日历安排未知。';
  });
})();
