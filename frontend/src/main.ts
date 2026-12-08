import { createApp } from 'vue'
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
router.afterEach(to => { document.title = `${String(to.meta.title || '工作台')} · 幕匠` })
window.addEventListener('beforeunload', event => {
  if (unresolvedWrites.size) { event.preventDefault(); event.returnValue = '' }
})
createApp(App).use(router).mount('#app')
void initializeSession(bootstrap)
