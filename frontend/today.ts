import { createApp, h, shallowRef } from 'vue'

interface Reminder {
  all_day?: boolean
  due: number | null
  text: string
  status: string
}

const time = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })

// 只消费首页的同一份快照。日期范围和投递状态均由服务端决定。
export function mountToday(host: Element) {
  const rows = shallowRef<readonly Reminder[] | null>(null)
  createApp({
    name: 'TodayReminders',
    setup() {
      return () => {
        if (!rows.value) return h('span', '正在读取日程…')
        if (!rows.value.length) return h('span', { class: 'emptyState' }, '今天暂无本机提醒')
        return h('ul', rows.value.map(row => h('li', [
          row.all_day ? h('small', '全天') : row.due ? h('time', { datetime: new Date(row.due * 1000).toISOString() }, time.format(row.due * 1000)) : h('small', '原定时间未知'),
          h('span', { title: row.text }, row.text),
          h('small', { class: 'stateLabel' }, row.status === '完成' ? '已触发' : row.status),
        ])))
      }
    },
  }).mount(host)
  return (next: readonly Reminder[]) => { rows.value = next }
}
