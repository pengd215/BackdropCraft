import { language, tr } from './i18n'
import { createApp, watchEffect } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import Workbench from './views/Workbench.vue'
import Dashboard from './views/Dashboard.vue'
import Jobs from './views/Jobs.vue'
import JobDetail from './views/JobDetail.vue'
import { initializeSession, unresolvedWrites } from './api'
import './style.css'

// Clear the secret before any asynchronous work, route initialization or network request.
const bootstrap = new URLSearchParams(window.location.hash.slice(1)).get('bootstrap')
if (window.location.hash) history.replaceState(history.state, '', window.location.pathname + window.location.search)
const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/workbench' },
    { path: '/workbench', component: Workbench, meta: { title: '工作台' } },
    { path: '/dashboard', component: Dashboard, meta: { title: '仪表盘' } },
    { path: '/jobs', component: Jobs, meta: { title: '任务进度' } },
    { path: '/jobs/:id', component: JobDetail, meta: { title: '任务详情' } },
    { path: '/:pathMatch(.*)*', redirect: '/workbench' },
  ],
  scrollBehavior: () => ({ top: 0 }),
})
watchEffect(() => {
  document.documentElement.lang = language.value
  // The native exit dialog follows the selected locale independently of the product name.
  const host = window as Window & { chrome?: { webview?: { postMessage: (message: string) => void } } }
  host.chrome?.webview?.postMessage('locale:' + language.value)
  document.title = tr(String(router.currentRoute.value.meta.title || '工作台')) + ' · BackdropCraft'
})
window.addEventListener('beforeunload', event => {
  if (unresolvedWrites.size) { event.preventDefault(); event.returnValue = '' }
})
createApp(App).use(router).mount('#app')
void initializeSession(bootstrap)
