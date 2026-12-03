import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import SettlementView from '@/views/SettlementView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 指标结算单有专属核对工作台，静态路由优先于下面的 /:moduleKey 动态路由。
    { path: '/settlement', name: 'settlement', component: SettlementView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
