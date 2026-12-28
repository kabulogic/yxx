/* global window, document, fetch, location, history */
const state = {
  config: null,
  me: null,
  csrf: '',
  view: 'dashboard',
  users: [],
  teams: [],
  anchors: [],
  pending: [],
  anchorFilters: { status: [], photo: [], hasStage: [], hasReal: [], gender: [], hasTeam: [] },
  permissionsMeta: null,
  selectedUserId: null,
  selectedTeamId: null,
};

const app = document.getElementById('app');
const esc = (value) => String(value == null ? '' : value)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

function roleLabel(role) {
  return role === 'director' ? '总监' : role === 'supervisor' ? '运营主管' : '运营';
}

function toast(message, kind = '') {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

async function api(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase();
  const headers = Object.assign({}, options.headers || {});
  if (method !== 'GET' && state.csrf) headers['X-CSRF-Token'] = state.csrf;
  let body = options.body;
  if (body && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(body);
  }
  const response = await fetch(path, { method, headers, body, credentials: 'same-origin' });
  const contentType = response.headers.get('content-type') || '';
  const data = contentType.includes('application/json') ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = data && data.detail ? data.detail : `请求失败（${response.status}）`;
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}

function modal(html, center = false) {
  const mask = document.createElement('div');
  mask.className = `modal-mask${center ? ' center' : ''}`;
  mask.innerHTML = `<div class="${center ? 'modal' : 'drawer'}">${html}</div>`;
  mask.addEventListener('click', (event) => { if (event.target === mask) mask.remove(); });
  document.body.appendChild(mask);
  return mask;
}

function closeOn(el, selector) {
  el.querySelectorAll(selector).forEach((btn) => btn.addEventListener('click', () => {
    const target = btn.closest('.modal-mask');
    if (target) target.remove();
  }));
}

function openAnchorPhotoPreview(url, name) {
  if (!url) return;
  const mask = modal(`<div class="photo-lightbox">
    <img src="${esc(url)}" alt="${esc(name || '主播照片')}" />
    <div class="modal-foot"><button type="button" class="btn" data-close>关闭</button></div>
  </div>`, true);
  mask.querySelector('.modal').classList.add('photo-lightbox-modal');
  closeOn(mask, '[data-close]');
}

function formField(label, inputHtml, required = false, hint = '') {
  return `<div class="field"><label>${esc(label)}${required ? '<span class="required">*</span>' : ''}</label>${inputHtml}${hint ? `<div class="hint">${esc(hint)}</div>` : ''}</div>`;
}

function options(items, selected, placeholder = '') {
  const parts = [];
  if (placeholder) parts.push(`<option value="">${esc(placeholder)}</option>`);
  for (const item of items) {
    const value = item.value == null ? item : item.value;
    const label = item.label == null ? item : item.label;
    parts.push(`<option value="${esc(value)}"${String(value) === String(selected) ? ' selected' : ''}>${esc(label)}</option>`);
  }
  return parts.join('');
}

function bindCopy(root) {
  root.querySelectorAll('[data-copy]').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(btn.dataset.copy);
      toast('已复制', 'success');
    } catch (err) {
      toast('复制失败，请手动复制');
    }
  }));
}

// ---------------------------------------------------------------- login
async function renderLogin() {
  const params = new URLSearchParams(location.search);
  let notice = '';
  const errorMessages = {
    admin_only: '后台仅对运营总监和运营主管开放，运营账号请使用飞书机器人。',
    oauth_tenant: '飞书返回的组织与所选公司不一致，请确认选择了正确的公司。',
    oauth_app: '该公司尚未配置可用的飞书应用，请联系平台管理员。',
    oauth_state: '登录状态已失效，请重新发起登录。',
    oauth_exchange: '飞书授权失败，请重试。',
    oauth_user: '无法读取飞书用户信息，请重试。',
    bind_tenant: '该飞书账号不属于绑定链接对应的公司。',
    bind_expired: '绑定链接已过期，请联系平台管理员重新生成。',
    bind_user: '绑定用户不存在或已停用。',
    unbound: '未找到对应的后台用户，请联系本公司总监或平台管理员。',
    tenant_disabled: '该公司已停用，请联系平台管理员。',
  };
  if (params.get('error')) {
    const code = params.get('error');
    const errorText = errorMessages[code] || code;
    notice = `<div class="alert alert-error">${esc(errorText)}</div>`;
  }
  if (params.get('bound')) notice = '<div class="alert alert-info">飞书账号绑定成功。</div>';
  const cfg = state.config || { platform_login: false, dev_login: false, feishu_oauth: false };
  const tenants = Array.isArray(cfg.feishu_tenants) ? cfg.feishu_tenants : [];
  const selectedTenant = params.get('tenant') || (tenants.length === 1 ? tenants[0].tenant_key : '');
  app.innerHTML = `
    <div class="login-page">
      <div class="login-card">
        <img class="login-logo" src="/admin/static/logo-vertical.png" alt="Baby Show Media 宝宝秀传媒" />
        <h1>运营管理后台</h1>
        <div class="sub">宝宝秀传媒 · 团队与运营数据管理</div>
        <div class="login-role-hint">仅支持运营总监和运营主管登录；运营账号请使用飞书机器人。</div>
        ${notice}
        ${cfg.feishu_oauth ? `
          ${tenants.length > 1 ? `<div class="field"><label>公司</label><select id="login-tenant">${options(tenants.map((t) => ({ value: t.tenant_key, label: t.name })), selectedTenant, '请选择公司')}</select></div>` : ''}
          <button class="btn btn-primary" id="feishu-login-btn" style="display:block;width:100%;text-align:center;padding:10px">飞书授权登录</button>
          <div class="hint" style="margin-top:8px;color:#646a73;font-size:12px">请选择本公司后用本公司飞书账号授权登录；未绑定飞书账号请联系本公司总监生成绑定链接。</div>` : ''}
        ${cfg.platform_login ? `
          <div class="login-section">
            <h3>平台管理员登录</h3>
            <form id="platform-login-form">
              ${formField('用户名', '<input id="platform-username" type="text" autocomplete="username" />', true)}
              ${formField('密码', '<input id="platform-password" type="password" autocomplete="current-password" />', true)}
              <button class="btn btn-primary" type="submit" style="width:100%">登录平台管理</button>
            </form>
          </div>` : ''}
        ${cfg.dev_login ? `
          <div class="login-section">
            <h3>开发登录（仅开发环境）</h3>
            <div id="dev-user-list" class="dev-users muted small">加载中...</div>
            <button class="btn" id="dev-login-btn" style="width:100%">以所选用户登录</button>
          </div>` : ''}
      </div>
    </div>`;
  const feishuLoginBtn = document.getElementById('feishu-login-btn');
  if (feishuLoginBtn) {
    feishuLoginBtn.addEventListener('click', () => {
      const select = document.getElementById('login-tenant');
      const tenant = select ? select.value : (tenants[0] ? tenants[0].tenant_key : '');
      if (tenants.length && !tenant) { toast('请先选择公司', 'error'); return; }
      location.href = '/api/auth/feishu/authorize' + (tenant ? `?tenant=${encodeURIComponent(tenant)}` : '');
    });
  }
  const form = document.getElementById('platform-login-form');
  if (form) {
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        const data = await api('/api/auth/platform-login', {
          method: 'POST',
          body: {
            username: document.getElementById('platform-username').value.trim(),
            password: document.getElementById('platform-password').value,
          },
        });
        state.me = data;
        state.csrf = data.csrf_token || '';
        history.replaceState(null, '', '/admin/');
        refresh();
      } catch (err) { toast(err.message, 'error'); }
    });
  }
  if (cfg.dev_login) {
    try {
      const users = await api('/api/auth/dev-users');
      const list = document.getElementById('dev-user-list');
      if (!users.length) {
        list.textContent = '暂无可用用户，请先由平台管理员创建公司。';
      } else {
        list.innerHTML = `<select id="dev-user-select">${options(
          users.map((u) => ({ value: `${u.tenant_key}::${u.user_id}`, label: `${u.tenant_name} / ${u.name}（${u.role}）` })),
        )}</select>`;
        document.getElementById('dev-login-btn').addEventListener('click', async () => {
          const value = document.getElementById('dev-user-select').value;
          const [tenant_key, user_id] = value.split('::');
          try {
            const data = await api('/api/auth/dev-login', { method: 'POST', body: { tenant_key, user_id } });
            state.me = data;
            state.csrf = data.csrf_token || '';
            history.replaceState(null, '', '/admin/');
            refresh();
          } catch (err) { toast(err.message, 'error'); }
        });
      }
    } catch (err) { /* ignore */ }
  }
}

// ---------------------------------------------------------------- platform
async function renderPlatform() {
  app.innerHTML = `
    <div class="shell">
      <div class="topbar">
        <div class="brand"><img class="brand-logo" src="/admin/static/logo.png" alt="Baby Show Media 宝宝秀传媒" /><span class="brand-divider"></span><span class="brand-title">飞书运营后台</span><span class="brand-sub">平台管理</span></div>
        <div class="topbar-right"><span>${esc(state.me.username || '平台管理员')}</span><button class="btn btn-small" id="logout-btn">退出</button></div>
      </div>
      <div class="layout">
        <div class="sidebar">
          <button class="nav-item active">公司管理</button>
        </div>
        <div class="main" id="main"><div class="loading">加载中...</div></div>
      </div>
    </div>`;
  document.getElementById('logout-btn').addEventListener('click', logout);
  const main = document.getElementById('main');
  const tenants = await api('/api/platform/tenants');
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">平台管理 / 公司管理</div><h2>公司管理</h2></div>
      <div class="actions"><button class="btn btn-primary" id="register-feishu-app-btn">+ 接入飞书自建应用</button><button class="btn" id="create-tenant-btn">+ 新建公司</button></div></div>
    <div class="card"><div class="table-wrap">
      <table><thead><tr><th>公司</th><th>tenant_key</th><th>飞书应用</th><th>总监</th><th>总监飞书</th><th>用户数</th><th>状态</th><th>创建时间</th><th>操作</th></tr></thead>
      <tbody>${tenants.length ? tenants.map((t) => `<tr>
        <td>${esc(t.name)}</td><td class="mono">${esc(t.tenant_key)}</td>
        <td>${t.feishu_app ? `<div class="mono small">${esc(t.feishu_app.app_id)}</div><span class="tag ${t.feishu_app.status === 'active' ? 'tag-green' : 'tag-orange'}">公司自建应用</span>` : '<span class="tag tag-orange">未配置</span>'}</td>
        <td>${esc(t.director_name || '—')}</td>
        <td>${t.director_bound ? '<span class="tag tag-green">已绑定</span>' : '<span class="tag tag-orange">未绑定</span>'}</td>
        <td>${t.user_count}</td>
        <td><span class="tag ${t.status === 'active' ? 'tag-green' : 'tag-orange'}">${esc(t.status)}</span></td>
        <td class="muted small">${esc(t.created_at || '')}</td>
        <td><div class="actions">${t.director_user_id ? `<button class="btn-link" data-platform-bind="${esc(t.tenant_key)}">生成总监绑定链接</button>` : ''}<button class="btn-link" data-platform-app="${esc(t.tenant_key)}">配置飞书应用</button><button class="btn-link" data-platform-edit="${esc(t.tenant_key)}">编辑公司</button></div></td></tr>`).join('') : '<tr><td colspan="9"><div class="empty">还没有公司，点击右上角接入飞书自建应用</div></td></tr>'}</tbody></table>
    </div></div>`;
  main.querySelectorAll('[data-platform-bind]').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      const data = await api(`/api/platform/tenants/${btn.dataset.platformBind}/director/bind-link`, { method: 'POST' });
      const mask = modal(`<h3>总监飞书绑定链接</h3>
        <p class="muted">把链接发给总监，15 分钟内用飞书授权后自动绑定并登录。</p>
        <div class="alert alert-info">如打开链接提示“没有 XX 的使用权限”，请公司飞书管理员在飞书管理后台把该员工加入应用「AI运营」的可用范围。</div>
        <pre class="detail">${esc(data.url)}</pre>
        <div class="modal-foot"><button class="btn" data-close>关闭</button><button class="btn btn-primary" data-copy="${esc(data.url)}">复制链接</button></div>`, true);
      closeOn(mask, '[data-close]');
      bindCopy(mask);
    } catch (err) { toast(err.message, 'error'); }
  }));
  main.querySelectorAll('[data-platform-app]').forEach((btn) => btn.addEventListener('click', () => {
    const tenant = tenants.find((t) => t.tenant_key === btn.dataset.platformApp);
    if (!tenant) return;
    const currentApp = tenant.feishu_app || null;
    const mask = modal(`<h3>配置飞书应用：${esc(tenant.name)}</h3>
      <form id="tenant-app-form">
        <div class="alert alert-info">填写该公司的企业自建应用凭据（App ID / App Secret）。应用必须属于 tenant_key <span class="mono">${esc(tenant.tenant_key)}</span>。首次配置或更换 App ID 必须填写 App Secret；只改其他信息可留空保持原密钥。</div>
        ${formField('App ID', `<input id="ta-app-id" type="text" value="${esc(currentApp ? currentApp.app_id : '')}" placeholder="只填 cli_ 开头的 App ID" />`, true, '只填写 App ID 本身，例如 cli_xxxxxxxx')}
        ${formField('App Secret', '<input id="ta-app-secret" type="password" autocomplete="new-password" placeholder="留空则保持原密钥" />', !currentApp)}
        <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
      </form>`, true);
    closeOn(mask, '[data-close]');
    mask.querySelector('#tenant-app-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        await api(`/api/platform/tenants/${tenant.tenant_key}/feishu-app`, { method: 'PUT', body: {
          app_id: mask.querySelector('#ta-app-id').value.trim(),
          app_secret: mask.querySelector('#ta-app-secret').value.trim() || null,
        }});
        mask.remove();
        toast('飞书应用已保存', 'success');
        renderPlatform();
      } catch (err) { toast(err.message, 'error'); }
    });
  }));
  main.querySelectorAll('[data-platform-edit]').forEach((btn) => btn.addEventListener('click', () => {
    const tenant = tenants.find((t) => t.tenant_key === btn.dataset.platformEdit);
    if (!tenant) return;
    const mask = modal(`<h3>编辑公司</h3>
      <form id="tenant-edit-form">
        ${formField('公司名称', `<input id="te-name" type="text" value="${esc(tenant.name)}" />`, true)}
        ${formField('状态', `<select id="te-status"><option value="active"${tenant.status === 'active' ? ' selected' : ''}>启用</option><option value="disabled"${tenant.status !== 'active' ? ' selected' : ''}>停用</option></select>`, true, '停用后该公司无法登录后台，机器人事件不再处理')}
        <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
      </form>`, true);
    closeOn(mask, '[data-close]');
    mask.querySelector('#tenant-edit-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        await api(`/api/platform/tenants/${tenant.tenant_key}`, { method: 'PATCH', body: {
          name: mask.querySelector('#te-name').value.trim(),
          status: mask.querySelector('#te-status').value,
        }});
        mask.remove();
        toast('公司已更新', 'success');
        renderPlatform();
      } catch (err) { toast(err.message, 'error'); }
    });
  }));
  document.getElementById('register-feishu-app-btn').addEventListener('click', () => {
    const mask = modal(`<h3>接入飞书自建应用</h3>
      <form id="register-feishu-app-form">
        <div class="alert alert-info">请先在客户公司的飞书开放平台创建企业自建应用（机器人），并开通消息、通讯录等权限，发布应用版本。建议同时开通 tenant:tenant:readonly 权限，可自动识别并校验公司。事件监听服务会自动发现新应用并建立长连接（默认每 10 秒检查一次）。<br>新公司必须填写总监姓名；已存在且已有总监的公司可留空。</div>
        ${formField('App ID', '<input id="fa-app-id" type="text" placeholder="只填 cli_ 开头的 App ID，不要带 app id 前缀" />', true, '只填写 App ID 本身，例如 cli_xxxxxxxx')}
        ${formField('App Secret', '<input id="fa-app-secret" type="password" autocomplete="new-password" />', true)}
        ${formField('总监姓名', '<input id="fa-director" type="text" placeholder="新公司必填；已有总监可留空" />', false, '新公司接入时请填写运营总监姓名；如果该公司已有总监可留空')}
        ${formField('公司名称', '<input id="fa-name" type="text" placeholder="可选，默认取飞书企业名称" />')}
        ${formField('tenant_key', '<input id="fa-tenant" type="text" placeholder="可选；应用已开通 tenant:tenant:readonly 时可留空" />', false, '应用已开通 tenant:tenant:readonly 时可留空，自动识别公司')}
        <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">接入</button></div>
      </form>`, true);
    closeOn(mask, '[data-close]');
    mask.querySelector('#register-feishu-app-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        await api('/api/platform/feishu-apps', { method: 'POST', body: {
          app_id: mask.querySelector('#fa-app-id').value.trim(),
          app_secret: mask.querySelector('#fa-app-secret').value.trim(),
          director_name: mask.querySelector('#fa-director').value.trim() || null,
          name: mask.querySelector('#fa-name').value.trim() || null,
          tenant_key: mask.querySelector('#fa-tenant').value.trim() || null,
        }});
        mask.remove();
        toast('飞书应用已接入，请为总监生成绑定链接', 'success');
        renderPlatform();
      } catch (err) { toast(err.message, 'error'); }
    });
  });
  document.getElementById('create-tenant-btn').addEventListener('click', () => {
    const mask = modal(`<h3>新建公司</h3>
      <form id="tenant-form">
        ${formField('公司名称', '<input id="tenant-name" type="text" />', true)}
        ${formField('tenant_key', '<input id="tenant-key" type="text" placeholder="飞书租户 key" />', true)}
        ${formField('总监姓名', '<input id="tenant-director" type="text" />', true)}
        ${formField('总监飞书 open_id', '<input id="tenant-openid" type="text" placeholder="可选，可稍后绑定" />')}
        <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">创建</button></div>
      </form>`, true);
    closeOn(mask, '[data-close]');
    mask.querySelector('#tenant-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        await api('/api/platform/tenants', { method: 'POST', body: {
          name: mask.querySelector('#tenant-name').value.trim(),
          tenant_key: mask.querySelector('#tenant-key').value.trim(),
          director_name: mask.querySelector('#tenant-director').value.trim(),
          director_open_id: mask.querySelector('#tenant-openid').value.trim() || null,
        }});
        mask.remove();
        toast('公司已创建', 'success');
        renderPlatform();
      } catch (err) { toast(err.message, 'error'); }
    });
  });
}

// ---------------------------------------------------------------- shell
async function logout() {
  try { await api('/api/auth/logout', { method: 'POST' }); } catch (err) { /* ignore */ }
  state.me = null;
  state.csrf = '';
  renderLogin();
}

function navItems() {
  const items = [
    ['dashboard', '工作台'], ['anchors', '主播管理'], ['teams', '团队管理'],
  ];
  if (state.me.role === 'director' || state.me.role === 'supervisor') items.push(['users', '用户管理']);
  if (state.me.role === 'director') items.push(['notifications', '通知设置']);
  if (state.me.role === 'director') items.push(['audit', '审计日志']);
  return items;
}

async function renderShell() {
  app.innerHTML = `
    <div class="shell">
      <div class="topbar">
        <div class="brand"><img class="brand-logo" src="/admin/static/logo.png" alt="Baby Show Media 宝宝秀传媒" /><span class="brand-divider"></span><span class="brand-title">飞书运营后台</span></div>
        <div class="topbar-right">
          <span>公司：<strong>${esc(state.me.tenant_name || state.me.tenant_key)}</strong></span>
          <span>${esc(state.me.name)}（${roleLabel(state.me.role)}）</span>
          <button class="btn btn-small" id="logout-btn">退出</button>
        </div>
      </div>
      <div class="layout">
        <div class="sidebar" id="sidebar"></div>
        <div class="main" id="main"><div class="loading">加载中...</div></div>
      </div>
    </div>`;
  document.getElementById('logout-btn').addEventListener('click', logout);
  const sidebar = document.getElementById('sidebar');
  sidebar.innerHTML = navItems().map(([key, label]) => `<button class="nav-item${state.view === key ? ' active' : ''}" data-view="${key}">${esc(label)}</button>`).join('')
    + '<div class="sidebar-brand"><img src="/admin/static/logo-vertical.png" alt="Baby Show Media 宝宝秀传媒" /></div>';
  sidebar.querySelectorAll('.nav-item').forEach((btn) => btn.addEventListener('click', () => {
    state.view = btn.dataset.view;
    renderShell();
  }));
  await renderView();
}

async function renderView() {
  const main = document.getElementById('main');
  if (!main) return;
  main.innerHTML = '<div class="loading">加载中...</div>';
  try {
    if (state.view === 'dashboard') await renderDashboard(main);
    else if (state.view === 'teams') await renderTeams(main);
    else if (state.view === 'team-detail') await renderTeamDetail(main);
    else if (state.view === 'anchors') await renderAnchors(main);
    else if (state.view === 'users') await renderUsers(main);
    else if (state.view === 'notifications') await renderNotificationSettings(main);
    else if (state.view === 'audit') await renderAudit(main);
    else await renderDashboard(main);
  } catch (err) {
    main.innerHTML = `<div class="card"><div class="alert alert-error">${esc(err.message)}</div></div>`;
  }
}

// ---------------------------------------------------------------- dashboard
async function renderDashboard(main) {
  const [teams, anchors, users, board] = await Promise.all([
    api('/api/admin/teams'),
    api('/api/admin/anchors'),
    api('/api/admin/users').catch(() => []),
    api('/api/admin/dashboard'),
  ]);
  const unbound = users.filter((u) => !u.feishu_bound).length;
  const performance = board.performance || [];
  const alerts = board.alerts || [];
  const missing = board.missing || { date: '', teams: [] };
  const fmt = (value) => Number(value || 0).toLocaleString('zh-CN');
  const levelClass = (level) => level === 'high' ? 'high' : level === 'medium' ? 'medium' : 'low';
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 工作台</div><h2>工作台</h2></div></div>
    <div class="stat-grid">
      <div class="stat" data-go="teams"><div class="num">${teams.length}</div><div class="label">团队</div></div>
      <div class="stat" data-go="anchors"><div class="num">${anchors.length}</div><div class="label">主播</div></div>
      <div class="stat" data-go="users"><div class="num">${unbound}</div><div class="label">未绑定飞书用户</div></div>
    </div>
    <div class="card">
      <h3 style="margin-top:0">快捷操作</h3>
      <div class="actions">
        ${state.me.role === 'director' ? '<button class="btn" data-go="users">新增用户</button><button class="btn" data-go="teams">新增团队</button><button class="btn" data-go="anchors">新增主播</button>' : ''}
      </div>
    </div>
    <div class="dashboard-panels">
      <div class="card dashboard-panel">
        <div class="panel-head"><h3>所有团本月业绩汇总</h3><span class="panel-month">${esc(board.month || '')}</span></div>
        <div class="panel-body panel-scroll">
          ${performance.length ? performance.map((item) => {
            const target = item.target_wave;
            const pct = target ? Math.min(100, Math.round((item.total_wave / target) * 100)) : 0;
            return `<div class="perf-row">
              <div class="perf-meta"><span>${esc(item.team_name)}</span><strong>${fmt(item.total_wave)}</strong></div>
              <div class="progress"><div style="width:${pct}%"></div></div>
              <div class="muted small">${target ? `保底 ${fmt(target)} · 完成 ${pct}%` : '未设置保底'}</div>
            </div>`;
          }).join('') : '<div class="empty">暂无业绩数据或未开通业绩权限</div>'}
        </div>
      </div>
      <div class="card dashboard-panel">
        <div class="panel-head"><h3>预警信息栏</h3><span class="panel-count">${alerts.length}</span></div>
        <div class="panel-body panel-scroll">
          ${alerts.length ? alerts.map((item) => `<div class="alert-item">
            <span class="alert-dot ${levelClass(item.level)}"></span>
            <div class="alert-content">
              <div class="alert-title">${esc(item.title)} <span class="muted small">${esc(item.team_name || '')}${item.anchor_name ? ' · ' + esc(item.anchor_name) : ''}</span></div>
              <div class="muted small">${esc(item.detail || '')}</div>
              <div class="muted small">${esc(item.date || '')}</div>
            </div>
          </div>`).join('') : '<div class="empty">暂无预警</div>'}
        </div>
      </div>
      <div class="card dashboard-panel">
        <div class="panel-head"><h3>缺报情况汇总</h3><span class="panel-month">${esc(missing.date || '')}</span></div>
        <div class="panel-body panel-scroll">
          ${(missing.teams || []).length ? missing.teams.map((team) => `<div class="missing-item">
            <strong>${esc(team.team_name)}</strong>
            <div class="missing-groups">${team.groups.map((group) => `<span class="tag tag-orange">${esc(group.label)}：${esc(group.types.join('、'))}</span>`).join(' ')}</div>
          </div>`).join('') : '<div class="empty">昨日无缺报</div>'}
        </div>
      </div>
    </div>`;
  main.querySelectorAll('[data-go]').forEach((el) => el.addEventListener('click', () => {
    state.view = el.dataset.go;
    renderShell();
  }));
}

// ---------------------------------------------------------------- users
function userFormHtml(user, managers, isEdit) {
  const isSupervisorViewer = state.me.role === 'supervisor';
  const roleDisabled = (isEdit && user.user_id === state.me.user_id) || isSupervisorViewer;
  const selectedRole = user ? user.role : 'operator';
  const defaultManager = ((managers.find((m) => m.role === 'director') || managers[0] || {}).user_id) || '';
  const selectedManager = user && user.manager_id ? user.manager_id : defaultManager;
  const roleOptions = isSupervisorViewer
    ? '<option value="operator" selected>运营</option>'
    : `<option value="operator"${selectedRole === 'operator' ? ' selected' : ''}>运营</option><option value="supervisor"${selectedRole === 'supervisor' ? ' selected' : ''}>运营主管</option><option value="director"${selectedRole === 'director' ? ' selected' : ''}>总监</option>`;
  return `
    ${formField('姓名', `<input id="user-name" type="text" value="${esc(user ? user.name : '')}" />`, true)}
    ${formField('角色', `<select id="user-role"${roleDisabled ? ' disabled' : ''}>${roleOptions}</select>`, true, isSupervisorViewer ? '运营主管只能新建运营' : (isEdit && user.user_id === state.me.user_id ? '不能修改自己的角色' : '可设置运营、运营主管、总监'))}
    ${formField('所属上级', `<div id="user-manager-field"><select id="user-manager">${options(managers.map((m) => ({ value: m.user_id, label: `${m.name}（${roleLabel(m.role)}）` })), selectedManager, '请选择上级')}</select></div>`, false, '运营可归属总监或运营主管；运营主管归属总监')}
    ${isEdit ? formField('状态', `<select id="user-status"><option value="active"${user.status === 'active' ? ' selected' : ''}>启用</option><option value="disabled"${user.status === 'disabled' ? ' selected' : ''}>停用</option></select>`) : ''}
    ${formField('飞书账号', `<div style="display:flex;gap:8px"><input id="user-openid" type="text" value="${esc(user ? user.feishu_open_id || '' : '')}" placeholder="可从飞书通讯录选择" /><button type="button" class="btn" id="pick-feishu-btn">从飞书选择</button></div>`, false, '从飞书通讯录选择后会自动填入姓名和 open_id')}
  `;
}

function openFeishuPicker(formMask) {
  const picker = modal(`<h3>从飞书通讯录选择人员</h3>
    <div class="toolbar">
      <input id="feishu-user-search" type="text" placeholder="搜索姓名或 open_id" style="flex:1" />
      <button class="btn" id="feishu-user-search-btn">搜索</button>
    </div>
    <div id="feishu-user-results" class="dev-users muted small">加载中...</div>
    <div class="modal-foot"><button class="btn" data-close>取消</button></div>`, true);
  closeOn(picker, '[data-close]');
  const results = picker.querySelector('#feishu-user-results');
  const load = async (query = '') => {
    results.innerHTML = '<div class="loading" style="padding:16px">加载中...</div>';
    try {
      const users = await api(`/api/admin/feishu/users?query=${encodeURIComponent(query)}`);
      if (!users.length) {
        results.innerHTML = '<div class="empty">没有匹配的飞书通讯录用户；请确认应用已开通通讯录权限且权限范围覆盖员工。</div>';
        return;
      }
      const missingNames = users.some((u) => u.name === u.open_id);
      results.innerHTML = `${missingNames ? '<div class="alert alert-warn">飞书返回的用户没有姓名（显示为 open_id）：请在飞书开放平台为应用开通 contact:user.base:readonly（获取用户基本信息）权限，并把通讯录权限范围设为全员或相关部门，然后发布应用版本。</div>' : ''}
        <table><thead><tr><th>姓名</th><th>open_id</th><th>操作</th></tr></thead><tbody>${users.map((u) => `<tr>
        <td>${u.name === u.open_id ? '<span class="muted">（姓名为空）</span>' : esc(u.name)}</td><td class="mono">${esc(u.open_id)}</td>
        <td><button class="btn-link" data-pick-openid="${esc(u.open_id)}" data-pick-name="${esc(u.name)}">选择</button></td>
      </tr>`).join('')}</tbody></table>`;
      results.querySelectorAll('[data-pick-openid]').forEach((btn) => btn.addEventListener('click', () => {
        const nameInput = formMask.querySelector('#user-name');
        const openIdInput = formMask.querySelector('#user-openid');
        if (nameInput && btn.dataset.pickName !== btn.dataset.pickOpenid) nameInput.value = btn.dataset.pickName;
        if (openIdInput) openIdInput.value = btn.dataset.pickOpenid;
        picker.remove();
        toast('已填入飞书联系人和 open_id', 'success');
      }));
    } catch (err) {
      results.innerHTML = `<div class="alert alert-error">${esc(err.message)}</div>`;
    }
  };
  const searchBtn = picker.querySelector('#feishu-user-search-btn');
  const searchInput = picker.querySelector('#feishu-user-search');
  searchBtn.addEventListener('click', () => load(searchInput.value.trim()));
  searchInput.addEventListener('keydown', (event) => { if (event.key === 'Enter') load(searchInput.value.trim()); });
  load('');
}

async function renderUsers(main) {
  const users = await api('/api/admin/users');
  state.users = users;
  const isDirector = state.me.role === 'director';
  const isSupervisor = state.me.role === 'supervisor';
  const managers = users.filter((u) => u.role === 'director' || u.role === 'supervisor');
  const canManage = (u) => isDirector || (isSupervisor && u.role === 'operator' && u.manager_id === state.me.user_id);
  const showActions = isDirector || isSupervisor;
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 用户管理</div><h2>用户管理</h2></div>
      <button class="btn btn-primary" id="create-user-btn">${isSupervisor ? '+ 新增运营' : '+ 新增用户'}</button></div>
    <div class="card"><div class="table-wrap"><table>
      <thead><tr><th>姓名</th><th>角色</th><th>所属上级</th><th>负责团</th><th>飞书账号</th><th>状态</th>${showActions ? '<th>操作</th>' : ''}</tr></thead>
      <tbody>${users.map((u) => {
        const managerName = u.manager_name || ((users.find((x) => x.user_id === u.manager_id) || {}).name) || '';
        return `<tr>
          <td>${esc(u.name)}</td>
          <td><span class="tag ${u.role === 'director' ? 'tag-blue' : u.role === 'supervisor' ? 'tag-orange' : ''}">${roleLabel(u.role)}</span></td>
          <td>${esc(managerName || (u.role === 'director' ? '—' : '未设置'))}</td>
          <td>${u.managed_teams.length ? u.managed_teams.map((t) => `<span class="chip">${esc(t.name)}</span>`).join(' ') : '<span class="muted">—</span>'}</td>
          <td>${u.feishu_bound ? `<span class="mono">${esc((u.feishu_open_id || '').slice(0, 8))}***</span>` : '<span class="tag tag-orange">未绑定</span>'}</td>
          <td><span class="tag ${u.status === 'active' ? 'tag-green' : 'tag-red'}">${u.status === 'active' ? '启用' : '停用'}</span></td>
          ${showActions ? `<td>${canManage(u) ? `<div class="actions">
            <button class="btn-link" data-edit-user="${esc(u.user_id)}">编辑</button>
            <button class="btn-link" data-permission-user="${esc(u.user_id)}">权限管理</button>
            ${u.role !== 'director' ? `<button class="btn-link" data-bind-user="${esc(u.user_id)}">绑定飞书</button>` : ''}
            ${u.feishu_bound ? `<button class="btn-link" data-unbind-user="${esc(u.user_id)}">解绑</button>` : ''}
            ${u.role !== 'director' && u.user_id !== state.me.user_id ? `<button class="btn-link" data-delete-user="${esc(u.user_id)}">删除</button>` : ''}
          </div>` : '<span class="muted small">—</span>'}</td>` : ''}
        </tr>`;
      }).join('')}</tbody></table></div>
      ${users.length ? '' : '<div class="empty">还没有用户</div>'}</div>`;

  const openUserForm = (user) => {
    const mask = modal(`<div class="drawer-head"><h3>${user ? '编辑用户' : (isSupervisor ? '新增运营' : '新增用户')}</h3><button class="close-btn" data-close>×</button></div>
      <form id="user-form" style="display:flex;flex-direction:column;height:100%">
        <div class="drawer-body">${userFormHtml(user, managers, !!user)}</div>
        <div class="drawer-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
      </form>`);
    closeOn(mask, '[data-close]');
    const pickBtn = mask.querySelector('#pick-feishu-btn');
    if (pickBtn) pickBtn.addEventListener('click', () => openFeishuPicker(mask));
    const roleSelectEl = mask.querySelector('#user-role');
    const managerField = mask.querySelector('#user-manager-field');
    const managerSelect = mask.querySelector('#user-manager');
    const syncManagerVisibility = () => {
      if (!managerField || !managerSelect) return;
      const role = roleSelectEl ? roleSelectEl.value : 'operator';
      const hide = isSupervisor || role === 'director';
      managerField.style.display = hide ? 'none' : '';
      if (hide) return;
      const current = managerSelect.value;
      const allowed = managers.filter((m) => (
        role === 'supervisor' ? m.role === 'director' : (m.role === 'director' || m.role === 'supervisor')
      ));
      managerSelect.innerHTML = options(
        allowed.map((m) => ({ value: m.user_id, label: `${m.name}（${roleLabel(m.role)}）` })),
        current || ((allowed[0] || {}).user_id) || '',
        '请选择上级',
      );
    };
    if (roleSelectEl) roleSelectEl.addEventListener('change', syncManagerVisibility);
    syncManagerVisibility();
    mask.querySelector('#user-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const role = roleSelectEl ? roleSelectEl.value : (user ? user.role : 'operator');
      const payload = {
        name: mask.querySelector('#user-name').value.trim(),
        feishu_open_id: mask.querySelector('#user-openid').value.trim() || null,
      };
      if (roleSelectEl) payload.role = role;
      if (!isSupervisor && role !== 'director') {
        payload.manager_id = managerSelect ? managerSelect.value || null : null;
      }
      try {
        if (user) {
          payload.status = mask.querySelector('#user-status').value;
          await api(`/api/admin/users/${user.user_id}`, { method: 'PATCH', body: payload });
        } else {
          await api('/api/admin/users', { method: 'POST', body: payload });
        }
        mask.remove();
        toast('保存成功', 'success');
        renderUsers(main);
      } catch (err) { toast(err.message, 'error'); }
    });
  };

  document.getElementById('create-user-btn').addEventListener('click', () => openUserForm(null));
  {
    main.querySelectorAll('[data-edit-user]').forEach((btn) => btn.addEventListener('click', () => openUserForm(users.find((u) => u.user_id === btn.dataset.editUser))));
    main.querySelectorAll('[data-permission-user]').forEach((btn) => btn.addEventListener('click', () => {
      openUserPermissionModal(users.find((u) => u.user_id === btn.dataset.permissionUser));
    }));
    main.querySelectorAll('[data-bind-user]').forEach((btn) => btn.addEventListener('click', async () => {
      try {
        const data = await api(`/api/admin/users/${btn.dataset.bindUser}/bind-link`, { method: 'POST' });
        const mask = modal(`<h3>飞书绑定链接</h3>
          <p class="muted">把下面的链接发给该用户，链接 15 分钟内有效；对方用飞书授权后自动绑定。</p>
          <div class="alert alert-info">如提示“没有 XX 的使用权限”，请公司飞书管理员把该员工加入应用的可用范围。运营账号绑定后不会进入后台，这是正常的，绑定后可使用机器人。</div>
          <pre class="detail" id="bind-url">${esc(data.url)}</pre>
          <div class="modal-foot"><button class="btn" data-close>关闭</button><button class="btn btn-primary" data-copy="${esc(data.url)}">复制链接</button></div>`, true);
        closeOn(mask, '[data-close]');
        bindCopy(mask);
      } catch (err) { toast(err.message, 'error'); }
    }));
    main.querySelectorAll('[data-unbind-user]').forEach((btn) => btn.addEventListener('click', async () => {
      if (!window.confirm('解绑后该用户无法登录后台和接收飞书卡片，确认解绑？')) return;
      try {
        await api(`/api/admin/users/${btn.dataset.unbindUser}/unbind`, { method: 'POST' });
        toast('已解绑', 'success');
        renderUsers(main);
      } catch (err) { toast(err.message, 'error'); }
    }));
    main.querySelectorAll('[data-delete-user]').forEach((btn) => btn.addEventListener('click', async () => {
      if (!window.confirm('确认删除该用户？删除后不可恢复；如仍负责团队需先转交。')) return;
      try {
        await api(`/api/admin/users/${btn.dataset.deleteUser}`, { method: 'DELETE' });
        toast('已删除', 'success');
        renderUsers(main);
      } catch (err) { toast(err.message, 'error'); }
    }));
  }
}

// ---------------------------------------------------------------- teams
function teamFormHtml(team, users) {
  const isSupervisorViewer = state.me.role === 'supervisor';
  const operators = isSupervisorViewer
    ? users.filter((u) => u.status === 'active' && (
      u.user_id === state.me.user_id || (u.role === 'operator' && u.manager_id === state.me.user_id)
    ))
    : users.filter((u) => u.status === 'active' && (u.role === 'operator' || u.role === 'supervisor'));
  const noOperators = operators.length === 0;
  return `
    ${noOperators ? '<div class="alert alert-warn">还没有可选的运营负责人。请先到【用户管理】新增运营（录入姓名），再回来编辑团队选择负责人。</div>' : ''}
    ${formField('团名', `<input id="team-name" type="text" value="${esc(team ? team.name : '')}" />`, true)}
    ${formField('直播间', `<input id="team-live-room" type="text" value="${esc(team && team.live_room ? team.live_room : '')}" placeholder="直播间名称或房间号" />`)}
    ${formField('班次', `<select id="team-shift">${options([{ value: '白班', label: '白班' }, { value: '晚班', label: '晚班' }], team ? (team.shift || '') : '', '请选择班次')}</select>`)}
    ${formField('带团运营', `<select id="team-owner"${noOperators ? ' disabled' : ''}>${options(operators.map((u) => ({ value: u.user_id, label: `${u.name}（${roleLabel(u.role)}）` })), team ? team.owner_operator_id : '', '请选择带团运营')}</select>`, true, noOperators ? '需要先创建运营人员' : '一个团只能有一个带团运营（运营或运营主管）')}
    ${formField('状态', `<select id="team-active"><option value="true"${!team || team.active ? ' selected' : ''}>启用</option><option value="false"${team && !team.active ? ' selected' : ''}>停用</option></select>`)}
  `;
}

async function renderTeams(main) {
  const [teams, users] = await Promise.all([
    api('/api/admin/teams'),
    state.me.role === 'director' || state.me.role === 'supervisor' ? api('/api/admin/users') : Promise.resolve([]),
  ]);
  state.teams = teams;
  const canEdit = state.me.role === 'director' || state.me.role === 'supervisor';
  const canCreate = state.me.role === 'director' || state.me.role === 'supervisor';
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 团队管理</div><h2>团队管理</h2></div>
      ${canCreate ? '<button class="btn btn-primary" id="create-team-btn">+ 新增团队</button>' : ''}</div>
    <div class="card"><div class="table-wrap"><table>
      <thead><tr><th>团名</th><th>直播间</th><th>班次</th><th>带团运营</th><th>主播数</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>${teams.map((t) => `<tr>
        <td>${esc(t.name)}</td>
        <td>${esc(t.live_room || '—')}</td>
        <td>${esc(t.shift || '—')}</td>
        <td>${esc(t.owner_operator_name || '未分配')}</td>
        <td>${t.anchor_count == null ? '—' : t.anchor_count}</td>
        <td><span class="tag ${t.active ? 'tag-green' : 'tag-orange'}">${t.active ? '启用' : '停用'}</span></td>
        <td><div class="actions"><button class="btn-link" data-team-detail="${esc(t.team_id)}">详情</button>${canEdit ? `<button class="btn-link" data-team-edit="${esc(t.team_id)}">编辑</button>` : ''}</div></td>
      </tr>`).join('')}</tbody></table></div>
      ${teams.length ? '' : '<div class="empty">还没有团队</div>'}</div>`;

  const openTeamForm = async (team) => {
    const mask = modal(`<div class="drawer-head"><h3>${team ? '编辑团队' : '新增团队'}</h3><button class="close-btn" data-close>×</button></div>
      <form id="team-form" style="display:flex;flex-direction:column;height:100%">
        <div class="drawer-body">${teamFormHtml(team, users)}</div>
        <div class="drawer-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
      </form>`);
    closeOn(mask, '[data-close]');
    mask.querySelector('#team-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const ownerId = mask.querySelector('#team-owner').value;
      if (!ownerId) { toast('请先选择负责人；如果没有运营，请到【用户管理】新增运营', 'error'); return; }
      const payload = {
        name: mask.querySelector('#team-name').value.trim(),
        live_room: mask.querySelector('#team-live-room').value.trim() || null,
        shift: mask.querySelector('#team-shift').value || null,
        owner_operator_id: ownerId,
        active: mask.querySelector('#team-active').value === 'true',
      };
      try {
        if (team) await api(`/api/admin/teams/${team.team_id}`, { method: 'PATCH', body: payload });
        else await api('/api/admin/teams', { method: 'POST', body: payload });
        mask.remove();
        toast('保存成功', 'success');
        renderTeams(main);
      } catch (err) { toast(err.message, 'error'); }
    });
  };

  if (canEdit) {
    if (canCreate) document.getElementById('create-team-btn').addEventListener('click', () => openTeamForm(null));
    main.querySelectorAll('[data-team-edit]').forEach((btn) => btn.addEventListener('click', () => openTeamForm(teams.find((t) => t.team_id === btn.dataset.teamEdit))));
  }
  main.querySelectorAll('[data-team-detail]').forEach((btn) => btn.addEventListener('click', () => {
    state.selectedTeamId = btn.dataset.teamDetail;
    state.view = 'team-detail';
    renderShell();
  }));
}

function teamAnchorStatusValue(anchor) {
  if (anchor.team_status) return anchor.team_status;
  return anchor.is_active ? 'active' : 'terminated';
}

function teamAnchorStatusHtml(anchor) {
  const status = teamAnchorStatusValue(anchor);
  if (status === 'active') return '<span class="tag tag-green">在团</span>';
  if (status === 'transferred') {
    return `<span class="tag tag-blue">换团${anchor.transfer_team_name ? `（${esc(anchor.transfer_team_name)}）` : ''}</span>`;
  }
  if (status === 'suspended') return '<span class="tag tag-orange">停播</span>';
  return '<span class="tag tag-red">解约</span>';
}

async function renderTeamDetail(main) {
  const teamId = state.selectedTeamId;
  if (!teamId) { state.view = 'teams'; return renderView(); }
  const team = await api(`/api/admin/teams/${teamId}`);
  const canEdit = state.me.role === 'director' || state.me.role === 'supervisor';
  const allAnchors = canEdit ? await api('/api/admin/anchors') : [];
  main.innerHTML = `
    <div class="page-head">
      <div><div class="breadcrumb"><button class="btn-link" id="back-teams">团队管理</button> / ${esc(team.name)}</div><h2>${esc(team.name)}</h2></div>
      <div class="actions">${canEdit ? '<button class="btn" id="edit-team-btn">编辑团队</button>' : ''}</div>
    </div>
    <div class="card">
      <div class="stat-grid" style="margin-bottom:0">
        <div><div class="muted small">带团运营</div><div>${esc(team.owner_operator_name || '未分配')}</div></div>
        <div><div class="muted small">直播间</div><div>${esc(team.live_room || '—')}</div></div>
        <div><div class="muted small">班次</div><div>${esc(team.shift || '—')}</div></div>
      </div>
    </div>
    <div class="card">
      <div class="page-head" style="margin-bottom:10px"><h3 style="margin:0">团内主播（${team.anchors.length}）</h3>
        ${canEdit ? '<button class="btn btn-primary btn-small" id="add-team-anchor-btn">+ 添加主播</button>' : ''}</div>
      <div class="table-wrap"><table>
        <thead><tr><th>主播</th><th>入团日期</th><th>离团日期</th><th>状态</th>${canEdit ? '<th>操作</th>' : ''}</tr></thead>
        <tbody>${team.anchors.length ? team.anchors.map((a) => {
          const anchorStatus = teamAnchorStatusValue(a);
          return `<tr>
          <td><div class="team-anchor-name">${anchorAvatarHtml(a)}<span>${esc(a.stage_name)}${a.real_name ? `<span class="muted small">（${esc(a.real_name)}）</span>` : ''}</span></div></td>
          <td>${a.joined_at ? esc(a.joined_at) : '<span class="tag tag-orange">待补齐</span>'}</td>
          <td>${esc(a.left_at || '—')}</td>
          <td>${teamAnchorStatusHtml(a)}</td>
          ${canEdit ? `<td><div class="actions">
            <button class="btn-link" data-edit-ta="${esc(a.anchor_id)}">编辑</button>
            ${anchorStatus === 'active' ? `<button class="btn-link" data-transfer-ta="${esc(a.anchor_id)}">换团</button>` : ''}
            ${anchorStatus === 'active' ? `<button class="btn-link" data-remove-ta="${esc(a.anchor_id)}">移除</button>` : ''}
          </div></td>` : ''}
        </tr>`;
        }).join('') : `<tr><td colspan="${canEdit ? 5 : 4}"><div class="empty">还没有主播</div></td></tr>`}</tbody>
      </table></div>
    </div>`;

  document.getElementById('back-teams').addEventListener('click', () => { state.view = 'teams'; renderShell(); });
  main.querySelectorAll('[data-anchor-photo]').forEach((btn) => btn.addEventListener('click', () => {
    const anchor = team.anchors.find((a) => a.anchor_id === btn.dataset.anchorPhoto);
    if (anchor && anchor.photo_url) openAnchorPhotoPreview(anchor.photo_url, anchor.stage_name);
  }));
  if (canEdit) {
    document.getElementById('edit-team-btn').addEventListener('click', async () => {
      const users = await api('/api/admin/users');
      const mask = modal(`<div class="drawer-head"><h3>编辑团队</h3><button class="close-btn" data-close>×</button></div>
        <form id="team-form" style="display:flex;flex-direction:column;height:100%">
          <div class="drawer-body">${teamFormHtml(team, users)}</div>
          <div class="drawer-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
        </form>`);
      closeOn(mask, '[data-close]');
      mask.querySelector('#team-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        try {
          const ownerId = mask.querySelector('#team-owner').value;
          if (!ownerId) { toast('请先选择负责人；如果没有运营，请到【用户管理】新增运营', 'error'); return; }
          await api(`/api/admin/teams/${teamId}`, { method: 'PATCH', body: {
            name: mask.querySelector('#team-name').value.trim(),
            live_room: mask.querySelector('#team-live-room').value.trim() || null,
            shift: mask.querySelector('#team-shift').value || null,
            owner_operator_id: ownerId,
            active: mask.querySelector('#team-active').value === 'true',
          }});
          mask.remove();
          toast('保存成功', 'success');
          renderView();
        } catch (err) { toast(err.message, 'error'); }
      });
    });
    document.getElementById('add-team-anchor-btn').addEventListener('click', () => {
      const available = allAnchors;
      const mask = modal(`<h3>添加主播到 ${esc(team.name)}</h3>
        <form id="ta-form">
          ${formField('主播', `<select id="ta-anchor">${options(available.map((a) => ({ value: a.anchor_id, label: `${a.stage_name}${a.real_name ? `（${a.real_name}）` : ''}` })), '', '请选择主播')}</select>`, true)}
          ${formField('入团日期', '<input id="ta-joined" type="date" value="' + new Date().toISOString().slice(0, 10) + '" />', true, '入团日期作为 30/45/60 天扶持周期的起始日期')}
          <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
        </form>`, true);
      closeOn(mask, '[data-close]');
      mask.querySelector('#ta-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        try {
          await api(`/api/admin/teams/${teamId}/anchor`, { method: 'POST', body: {
            anchor_id: mask.querySelector('#ta-anchor').value,
            joined_at: mask.querySelector('#ta-joined').value || null,
            is_active: true,
          }});
          mask.remove();
          toast('已添加', 'success');
          renderView();
        } catch (err) { toast(err.message, 'error'); }
      });
    });
    main.querySelectorAll('[data-edit-ta]').forEach((btn) => btn.addEventListener('click', () => {
      const anchor = team.anchors.find((a) => a.anchor_id === btn.dataset.editTa);
      const status = teamAnchorStatusValue(anchor);
      const statusField = status === 'transferred'
        ? `<div class="field"><label>状态</label><div>${teamAnchorStatusHtml(anchor)}</div></div>`
        : `<div class="field"><label>状态</label><select id="ta-status">
            <option value="active"${status === 'active' ? ' selected' : ''}>在团</option>
            <option value="suspended"${status === 'suspended' ? ' selected' : ''}>停播</option>
            <option value="terminated"${status === 'terminated' ? ' selected' : ''}>解约</option>
          </select></div>`;
      const mask = modal(`<h3>编辑团-主播关系</h3>
        <form id="ta-edit-form">
          ${formField('入团日期', `<input id="ta-joined" type="date" value="${esc(anchor.joined_at || '')}" />`)}
          ${formField('离团日期', `<input id="ta-left" type="date" value="${esc(anchor.left_at || '')}" />`)}
          ${statusField}
          <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
        </form>`, true);
      closeOn(mask, '[data-close]');
      mask.querySelector('#ta-edit-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        const payload = {
          joined_at: mask.querySelector('#ta-joined').value || null,
          left_at: mask.querySelector('#ta-left').value || null,
        };
        const statusSelect = mask.querySelector('#ta-status');
        if (statusSelect) payload.status = statusSelect.value;
        try {
          await api(`/api/admin/teams/${teamId}/anchor/${anchor.anchor_id}`, { method: 'PATCH', body: payload });
          mask.remove();
          toast('保存成功', 'success');
          renderView();
        } catch (err) { toast(err.message, 'error'); }
      });
    }));
    main.querySelectorAll('[data-remove-ta]').forEach((btn) => btn.addEventListener('click', async () => {
      if (!window.confirm('确认将该主播移出该团？状态将标记为解约，历史数据会保留。')) return;
      try {
        await api(`/api/admin/teams/${teamId}/anchor/${btn.dataset.removeTa}`, { method: 'PATCH', body: {
          status: 'terminated', left_at: new Date().toISOString().slice(0, 10),
        }});
        toast('已移出', 'success');
        renderView();
      } catch (err) { toast(err.message, 'error'); }
    }));
    main.querySelectorAll('[data-transfer-ta]').forEach((btn) => btn.addEventListener('click', async () => {
      const anchor = team.anchors.find((a) => a.anchor_id === btn.dataset.transferTa);
      if (!anchor) return;
      let allTeams = [];
      try { allTeams = await api('/api/admin/teams'); } catch (err) { toast(err.message, 'error'); return; }
      const candidates = allTeams.filter((t) => t.team_id !== teamId && t.active !== false);
      if (!candidates.length) { toast('没有可更换的目标团', 'error'); return; }
      const mask = modal(`<h3>换团：${esc(anchor.stage_name)}</h3>
        <form id="ta-transfer-form">
          <div class="alert alert-info">确认后本团该主播状态标记为“换团（目标团）”，离团日期更新为今天；目标团将新增该主播，状态为在团。</div>
          ${formField('目标团', `<select id="ta-transfer-team">${options(candidates.map((t) => ({ value: t.team_id, label: t.name })), '', '请选择目标团')}</select>`, true)}
          <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">确认换团</button></div>
        </form>`, true);
      closeOn(mask, '[data-close]');
      mask.querySelector('#ta-transfer-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        const toTeamId = mask.querySelector('#ta-transfer-team').value;
        if (!toTeamId) { toast('请选择目标团', 'error'); return; }
        try {
          await api(`/api/admin/teams/${teamId}/anchor/${anchor.anchor_id}/transfer`, {
            method: 'POST', body: { to_team_id: toTeamId },
          });
          mask.remove();
          toast('换团成功', 'success');
          renderView();
        } catch (err) { toast(err.message, 'error'); }
      });
    }));
  }
}

// ---------------------------------------------------------------- anchors
function genderLabel(gender) {
  return gender === 'male' ? '男' : gender === 'female' ? '女' : '—';
}

function anchorAvatarHtml(anchor) {
  if (anchor.photo_url) {
    return `<button type="button" class="anchor-photo-trigger" data-anchor-photo="${esc(anchor.anchor_id)}" title="点击预览照片" aria-label="预览${esc(anchor.stage_name)}的照片"><img class="anchor-avatar" src="${esc(anchor.photo_url)}" alt="${esc(anchor.stage_name)}" /></button>`;
  }
  return `<div class="anchor-avatar placeholder">${esc((anchor.stage_name || '?').slice(0, 1))}</div>`;
}

const MAX_PHOTO_FILE_BYTES = 20 * 1024 * 1024;

function fileToPhotoData(file) {
  return new Promise((resolve, reject) => {
    if (!file || !file.type.startsWith('image/')) {
      reject(new Error('请选择 PNG/JPG/WebP 图片'));
      return;
    }
    if (file.size > MAX_PHOTO_FILE_BYTES) {
      reject(new Error('图片不能超过 20MB'));
      return;
    }
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('读取图片失败'));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error('图片格式不支持'));
      img.onload = () => {
        const max = 600;
        const scale = Math.min(1, max / Math.max(img.width, img.height));
        const width = Math.max(1, Math.round(img.width * scale));
        const height = Math.max(1, Math.round(img.height * scale));
        const canvas = document.createElement('canvas');
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, width, height);
        ctx.drawImage(img, 0, 0, width, height);
        resolve(canvas.toDataURL('image/jpeg', 0.86));
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('读取文件失败'));
    reader.onload = () => {
      const text = String(reader.result || '');
      const comma = text.indexOf(',');
      resolve(comma >= 0 ? text.slice(comma + 1) : text);
    };
    reader.readAsDataURL(file);
  });
}

function anchorFormHtml(anchor) {
  const gender = anchor ? (anchor.gender || 'unknown') : 'unknown';
  const preview = anchor && anchor.photo_url
    ? `<img src="${esc(anchor.photo_url)}" alt="${esc(anchor.stage_name || '')}" />`
    : '<div class="anchor-avatar placeholder">＋</div>';
  return `
    <div class="field">
      <label>主播照片</label>
      <div class="photo-picker">
        <div class="anchor-photo-preview photo-picker-box" id="anchor-photo-preview" role="button" tabindex="0" title="点击选择照片">
          <div id="anchor-photo-content" class="photo-picker-content">${preview}</div>
          <div class="photo-camera-overlay" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M4 8.5A2.5 2.5 0 0 1 6.5 6h2l1.2-2h4.6l1.2 2h2A2.5 2.5 0 0 1 20 8.5v8A2.5 2.5 0 0 1 17.5 19h-11A2.5 2.5 0 0 1 4 16.5z"></path>
              <circle cx="12" cy="12.5" r="3.2"></circle>
            </svg>
          </div>
        </div>
        <div class="photo-controls">
          <input id="anchor-photo" class="photo-file-input" type="file" accept="image/png,image/jpeg,image/webp" />
          <div class="hint">点击照片选择图片；支持 PNG/JPG/WebP，最大 20MB，系统会自动压缩</div>
          <button type="button" class="btn-link" id="anchor-photo-remove">移除照片</button>
        </div>
      </div>
    </div>
    ${formField('艺名', `<input id="anchor-stage" type="text" value="${esc(anchor ? anchor.stage_name : '')}" />`, true)}
    ${formField('真实姓名', `<input id="anchor-real" type="text" value="${esc(anchor ? anchor.real_name || '' : '')}" />`)}
    ${formField('性别', `<select id="anchor-gender" required><option value=""${gender === 'unknown' ? ' selected' : ''} disabled>请选择</option><option value="male"${gender === 'male' ? ' selected' : ''}>男</option><option value="female"${gender === 'female' ? ' selected' : ''}>女</option></select>`)}
    ${formField('状态', `<select id="anchor-status"><option value="trial"${!anchor || anchor.status === 'trial' ? ' selected' : ''}>试播</option><option value="active"${anchor && anchor.status === 'active' ? ' selected' : ''}>在播</option><option value="suspended"${anchor && anchor.status === 'suspended' ? ' selected' : ''}>停播</option><option value="terminated"${anchor && anchor.status === 'terminated' ? ' selected' : ''}>解约</option></select>`)}
    ${formField('首播日期', `<input id="anchor-first-live" type="date" value="${esc(anchor && anchor.first_live_date ? anchor.first_live_date : '')}" />`, false, '选填，不能晚于今天')}
  `;
}

let anchorFilterPopover = null;
let anchorFilterPopoverClose = null;

function closeAnchorFilterPopover() {
  if (anchorFilterPopover) { anchorFilterPopover.remove(); anchorFilterPopover = null; }
  if (anchorFilterPopoverClose) {
    document.removeEventListener('mousedown', anchorFilterPopoverClose);
    anchorFilterPopoverClose = null;
  }
}

async function renderAnchors(main) {
  const anchors = await api('/api/admin/anchors');
  state.anchors = anchors;
  const canEdit = state.me.role === 'director' || state.me.role === 'supervisor';
  const filters = state.anchorFilters || { status: [], photo: [], hasStage: [], hasReal: [], gender: [], hasTeam: [] };
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 主播管理</div><h2>主播管理</h2></div>
      ${canEdit ? `<div class="actions">
        <button class="btn" id="anchor-template-btn">下载导入模板</button>
        <button class="btn" id="anchor-import-btn">批量导入</button>
        <button class="btn btn-primary" id="create-anchor-btn">+ 新增主播</button>
      </div>` : ''}</div>
    <div class="card">
      <div class="table-wrap" id="anchor-table-wrap"></div>
    </div>`;
  const tableWrap = document.getElementById('anchor-table-wrap');

  function openAnchorForm(anchor) {
    let photoData = null;
    let removePhoto = false;
    const mask = modal(`<div class="drawer-head"><h3>${anchor ? '编辑主播' : '新增主播'}</h3><button class="close-btn" data-close>×</button></div>
      <form id="anchor-form" style="display:flex;flex-direction:column;height:100%">
        <div class="drawer-body">${anchorFormHtml(anchor)}</div>
        <div class="drawer-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
      </form>`);
    closeOn(mask, '[data-close]');
    const photoInput = mask.querySelector('#anchor-photo');
    const previewBox = mask.querySelector('#anchor-photo-preview');
    const previewContent = mask.querySelector('#anchor-photo-content');
    const removeButton = mask.querySelector('#anchor-photo-remove');
    previewBox.addEventListener('click', () => photoInput.click());
    previewBox.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        photoInput.click();
      }
    });
    photoInput.addEventListener('change', async () => {
      const file = photoInput.files && photoInput.files[0];
      if (!file) return;
      try {
        photoData = await fileToPhotoData(file);
        removePhoto = false;
        previewContent.innerHTML = `<img src="${esc(photoData)}" alt="主播照片预览" />`;
      } catch (err) {
        photoInput.value = '';
        toast(err.message, 'error');
      }
    });
    removeButton.addEventListener('click', () => {
      photoData = null;
      removePhoto = true;
      photoInput.value = '';
      previewContent.innerHTML = '<div class="anchor-avatar placeholder">＋</div>';
    });
    mask.querySelector('#anchor-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const gender = mask.querySelector('#anchor-gender').value;
      if (!gender) {
        toast('请选择主播性别', 'error');
        return;
      }
      const payload = {
        stage_name: mask.querySelector('#anchor-stage').value.trim(),
        real_name: mask.querySelector('#anchor-real').value.trim() || null,
        gender,
        status: mask.querySelector('#anchor-status').value,
        first_live_date: mask.querySelector('#anchor-first-live').value || null,
      };
      if (photoData) payload.photo = photoData;
      else if (anchor && removePhoto) payload.photo_remove = true;
      try {
        if (anchor) await api(`/api/admin/anchors/${anchor.anchor_id}`, { method: 'PATCH', body: payload });
        else await api('/api/admin/anchors', { method: 'POST', body: payload });
        mask.remove();
        toast('保存成功', 'success');
        renderAnchors(main);
      } catch (err) { toast(err.message, 'error'); }
    });
  }

  function openAnchorImportModal() {
    const mask = modal(`<h3>批量导入主播（Excel / 图片）</h3>
      <div class="alert alert-info">可一次选择多个文件：<br/>• 只选 Excel：按 Excel 更新/新建主播信息；<br/>• 只选图片：按图片文件名作为艺名建档；<br/>• Excel 和图片一起选：Excel 更新信息，图片按文件名补充或更新照片。<br/>图片命名需与艺名一致，支持 jpg/jpeg/png/webp；可先下载模板按格式填写 Excel；模板中的「首播日期」会写入主播档案。</div>
      <form id="anchor-import-form">
        <div class="field">
          <label>选择文件<span class="required">*</span></label>
          <input id="anchor-import-file" type="file" accept=".xlsx,.jpg,.jpeg,.png,.webp" multiple />
          <div class="hint">支持同时选择多个 Excel 和图片；单张图片不超过 20MB、会自动压缩，单个 Excel 不超过 5MB</div>
        </div>
        <div id="anchor-import-result"></div>
        <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">开始导入</button></div>
      </form>`, true);
    closeOn(mask, '[data-close]');
    mask.querySelector('#anchor-import-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const fileInput = mask.querySelector('#anchor-import-file');
      const files = Array.from(fileInput.files || []);
      if (!files.length) { toast('请选择 Excel 或图片文件', 'error'); return; }
      const result = mask.querySelector('#anchor-import-result');
      const submitButton = mask.querySelector('#anchor-import-form button[type=submit]');
      submitButton.disabled = true;
      result.innerHTML = '<div class="alert alert-info">正在处理文件，请稍候...</div>';
      try {
        const payloadFiles = [];
        for (const file of files) {
          const name = file.name || '';
          const lower = name.toLowerCase();
          if (lower.endsWith('.xlsx')) {
            payloadFiles.push({ filename: name, content_base64: await fileToBase64(file) });
          } else if (/\.(jpg|jpeg|png|webp)$/.test(lower)) {
            payloadFiles.push({ filename: name, data_url: await fileToPhotoData(file) });
          } else {
            throw new Error(`不支持的文件类型：${name}`);
          }
        }
        const data = await api('/api/admin/anchors/import-batch', {
          method: 'POST', body: { files: payloadFiles },
        });
        const errors = data.errors || [];
        if (data.failed) {
          result.innerHTML = `<div class="alert alert-warn">导入完成：新增 ${data.created}，更新 ${data.updated}，照片 ${data.photos}，失败 ${data.failed}</div>
            ${errors.length ? `<div class="alert alert-error"><strong>失败明细：</strong><br/>${errors.map((item) => `${item.file ? esc(item.file) + ' ' : ''}${item.row ? '第 ' + item.row + ' 行：' : ''}${esc(item.message)}`).join('<br/>')}</div>` : ''}`;
          toast('部分数据导入失败，请查看错误明细', 'error');
        } else {
          mask.remove();
          toast(`导入成功：新增 ${data.created}，更新 ${data.updated}，照片 ${data.photos}`, 'success');
        }
        await renderAnchors(main);
      } catch (err) {
        result.innerHTML = `<div class="alert alert-error">${esc(err.message)}</div>`;
        submitButton.disabled = false;
      }
    });
  }

  const filterKeys = {
    photo: 'photo', stage: 'hasStage', real: 'hasReal', gender: 'gender', team: 'hasTeam', status: 'status',
  };
  const filterLabels = {
    photo: '照片', stage: '艺名', real: '真实姓名', gender: '性别', team: '所属团', status: '状态',
  };
  function columnOptions(key) {
    const sorted = (values) => Array.from(new Set(values)).sort((a, b) => String(a).localeCompare(String(b), 'zh-CN'));
    if (key === 'photo') {
      return [['has', '有照片'], ['none', '无照片']];
    }
    if (key === 'stage') {
      const names = sorted(anchors.map((a) => String(a.stage_name || '').trim()));
      const options = names.filter(Boolean).map((name) => [name, name]);
      if (!options.some(([value]) => value === '__EMPTY__')) options.push(['__EMPTY__', '（空）']);
      return options;
    }
    if (key === 'real') {
      const names = sorted(anchors.map((a) => String(a.real_name || '').trim()));
      const options = names.filter(Boolean).map((name) => [name, name]);
      if (!options.some(([value]) => value === '__EMPTY__')) options.push(['__EMPTY__', '（空）']);
      return options;
    }
    if (key === 'gender') {
      const labels = { male: '男', female: '女', unknown: '未填写' };
      const values = sorted(anchors.map((a) => a.gender || 'unknown'));
      if (!values.includes('unknown')) values.push('unknown');
      return values.map((value) => [value, labels[value] || value]);
    }
    if (key === 'team') {
      const names = sorted(anchors.flatMap((a) => (a.teams || []).map((t) => t.name)));
      const options = names.map((name) => [name, name]);
      if (!options.some(([value]) => value === '__EMPTY__')) options.push(['__EMPTY__', '（未分配）']);
      return options;
    }
    if (key === 'status') {
      const labels = { trial: '试播', active: '在播', suspended: '停播', terminated: '解约' };
      return sorted(anchors.map((a) => a.status)).map((value) => [value, labels[value] || value]);
    }
    return [];
  }
  function openColumnFilter(key, trigger) {
    closeAnchorFilterPopover();
    const field = filterKeys[key];
    const items = columnOptions(key);
    const selected = new Set(filters[field] || []);
    const popover = document.createElement('div');
    popover.className = 'filter-popover';
    popover.innerHTML = `<div class="filter-popover-title">筛选：${esc(filterLabels[key])}</div>
      <div class="filter-popover-search"><input type="text" id="filter-popover-search" placeholder="搜索筛选值，支持模糊匹配" autocomplete="off" /></div>
      <label class="filter-select-all"><input type="checkbox" id="filter-select-all" /><span>选择全部</span></label>
      <div class="filter-popover-options" id="filter-popover-options"></div>
      <div class="filter-popover-foot"><button type="button" class="btn-link" data-filter-clear>清空</button><button type="button" class="btn btn-small btn-primary" data-filter-done>确定</button></div>`;
    document.body.appendChild(popover);
    const rect = trigger.getBoundingClientRect();
    popover.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - 250))}px`;
    popover.style.top = `${rect.bottom + 6}px`;
    anchorFilterPopover = popover;
    const onMouseDown = (event) => {
      if (anchorFilterPopover && !anchorFilterPopover.contains(event.target)) closeAnchorFilterPopover();
    };
    anchorFilterPopoverClose = onMouseDown;
    document.addEventListener('mousedown', onMouseDown);
    const searchInput = popover.querySelector('#filter-popover-search');
    const selectAllInput = popover.querySelector('#filter-select-all');
    const optionsBox = popover.querySelector('#filter-popover-options');
    let query = '';
    const visibleItems = () => {
      const keyword = query.trim().toLowerCase();
      if (!keyword) return items;
      return items.filter(([value, label]) => (
        String(label).toLowerCase().includes(keyword) || String(value).toLowerCase().includes(keyword)
      ));
    };
    const syncSelected = () => {
      filters[field] = Array.from(selected);
      state.anchorFilters = { ...filters };
      renderRows();
    };
    const syncSelectAll = () => {
      const visible = visibleItems();
      const checkedCount = visible.filter(([value]) => selected.has(value)).length;
      selectAllInput.checked = visible.length > 0 && checkedCount === visible.length;
      selectAllInput.indeterminate = checkedCount > 0 && checkedCount < visible.length;
      selectAllInput.disabled = visible.length === 0;
    };
    const renderOptions = () => {
      const visible = visibleItems();
      optionsBox.innerHTML = visible.length
        ? visible.map(([value, label]) => `<label class="filter-option"><input type="checkbox" data-filter-value="${esc(value)}"${selected.has(value) ? ' checked' : ''} /><span>${esc(label)}</span></label>`).join('')
        : '<div class="filter-empty">没有匹配的选项</div>';
      optionsBox.querySelectorAll('input[data-filter-value]').forEach((checkbox) => checkbox.addEventListener('change', () => {
        if (checkbox.checked) selected.add(checkbox.dataset.filterValue);
        else selected.delete(checkbox.dataset.filterValue);
        syncSelected();
        syncSelectAll();
      }));
      syncSelectAll();
    };
    searchInput.addEventListener('input', () => {
      query = searchInput.value || '';
      renderOptions();
    });
    selectAllInput.addEventListener('change', () => {
      const visible = visibleItems();
      if (selectAllInput.checked) visible.forEach(([value]) => selected.add(value));
      else visible.forEach(([value]) => selected.delete(value));
      syncSelected();
      renderOptions();
    });
    popover.querySelector('[data-filter-clear]').addEventListener('click', () => {
      selected.clear();
      syncSelected();
      renderOptions();
    });
    popover.querySelector('[data-filter-done]').addEventListener('click', closeAnchorFilterPopover);
    renderOptions();
  }

  function renderRows() {
    const statusFilter = filters.status || [];
    const photoFilter = filters.photo || [];
    const stageFilter = filters.hasStage || [];
    const realFilter = filters.hasReal || [];
    const genderFilter = filters.gender || [];
    const teamFilter = filters.hasTeam || [];
    const filtered = anchors.filter((a) => {
      if (statusFilter.length && !statusFilter.includes(a.status)) return false;
      if (photoFilter.length) {
        const match = photoFilter.some((value) => value === 'has' ? !!a.photo_url : value === 'none' ? !a.photo_url : false);
        if (!match) return false;
      }
      const stageValue = String(a.stage_name || '').trim() || '__EMPTY__';
      if (stageFilter.length && !stageFilter.includes(stageValue)) return false;
      const realValue = String(a.real_name || '').trim() || '__EMPTY__';
      if (realFilter.length && !realFilter.includes(realValue)) return false;
      if (genderFilter.length && !genderFilter.includes(a.gender || 'unknown')) return false;
      if (teamFilter.length) {
        const teams = a.teams || [];
        const match = teamFilter.some((value) => (
          value === '__EMPTY__' ? teams.length === 0 : teams.some((t) => t.name === value)
        ));
        if (!match) return false;
      }
      return true;
    });
    const hasFilter = !!(statusFilter.length || photoFilter.length || stageFilter.length || realFilter.length
      || genderFilter.length || teamFilter.length);
    const active = (key) => (filters[filterKeys[key]] || []).length > 0;
    const filterHeader = (key, label) => `<th><div class="col-head${active(key) ? ' active' : ''}" data-filter-trigger="${key}" role="button" tabindex="0" title="点击筛选${label}"><span>${label}</span><span class="filter-icon"><svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M2 3h12l-4.5 5v4.2l-3 1.3V8z"></path></svg></span></div></th>`;
    tableWrap.innerHTML = `<table>
      <thead><tr>${filterHeader('photo', '照片')}${filterHeader('stage', '艺名')}${filterHeader('real', '真实姓名')}${filterHeader('gender', '性别')}<th>首播日期</th>${filterHeader('team', '所属团')}${filterHeader('status', '状态')}${canEdit ? '<th>操作</th>' : ''}</tr></thead>
      <tbody>${filtered.length ? filtered.map((a) => `<tr>
        <td>${anchorAvatarHtml(a)}</td>
        <td>${esc(a.stage_name)}</td><td>${esc(a.real_name || '—')}</td>
        <td>${genderLabel(a.gender)}</td>
        <td>${a.first_live_date ? esc(a.first_live_date) : '<span class="tag tag-orange">待补齐</span>'}</td>
        <td>${(a.teams || []).map((t) => `<span class="chip">${esc(t.name)}</span>`).join(' ') || '<span class="muted">—</span>'}</td>
        <td><span class="tag ${a.status === 'active' ? 'tag-green' : a.status === 'trial' ? 'tag-blue' : a.status === 'suspended' ? 'tag-orange' : 'tag-red'}">${a.status === 'active' ? '在播' : a.status === 'trial' ? '试播' : a.status === 'suspended' ? '停播' : '解约'}</span></td>
        ${canEdit ? `<td><button class="btn-link" data-edit-anchor="${esc(a.anchor_id)}">编辑</button></td>` : ''}
      </tr>`).join('') : `<tr><td colspan="${canEdit ? 8 : 7}"><div class="empty">${hasFilter ? '没有符合条件的主播' : '还没有主播'}</div></td></tr>`}</tbody></table>`;
    tableWrap.querySelectorAll('[data-filter-trigger]').forEach((button) => {
      button.addEventListener('click', (event) => {
        event.stopPropagation();
        openColumnFilter(button.dataset.filterTrigger, button);
      });
      button.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          openColumnFilter(button.dataset.filterTrigger, button);
        }
      });
    });
    tableWrap.querySelectorAll('[data-anchor-photo]').forEach((btn) => btn.addEventListener('click', () => {
      const anchor = anchors.find((a) => a.anchor_id === btn.dataset.anchorPhoto);
      if (anchor && anchor.photo_url) openAnchorPhotoPreview(anchor.photo_url, anchor.stage_name);
    }));
    if (canEdit) {
      tableWrap.querySelectorAll('[data-edit-anchor]').forEach((btn) => btn.addEventListener('click', () => {
        openAnchorForm(anchors.find((a) => a.anchor_id === btn.dataset.editAnchor));
      }));
    }
  }

  if (canEdit) {
    document.getElementById('create-anchor-btn').addEventListener('click', () => openAnchorForm(null));
    document.getElementById('anchor-import-btn').addEventListener('click', () => openAnchorImportModal());
    document.getElementById('anchor-template-btn').addEventListener('click', () => {
      window.location.href = '/api/admin/anchors/import-template';
    });
  }
  renderRows();
}

// ---------------------------------------------------------------- permissions
async function openUserPermissionModal(user) {
  if (!user) return;
  let data;
  try {
    data = await api(`/api/admin/users/${user.user_id}/sensitive-permissions`);
  } catch (err) { toast(err.message, 'error'); return; }
  if (data.role !== 'operator') {
    const message = data.role === 'director'
      ? '总监是超级管理员，拥有后台及机器人全部功能权限，无需单独配置。'
      : '运营主管默认可访问后台，并管理本人及自己管辖运营名下的团队，无需配置敏感数据开关。';
    const infoMask = modal(`<h3>权限管理 · ${esc(user.name)}</h3>
      <div class="alert alert-info">${esc(message)}</div>
      <div class="modal-foot"><button class="btn btn-primary" data-close>知道了</button></div>`, true);
    closeOn(infoMask, '[data-close]');
    return;
  }
  const labels = data.labels || {};
  const rows = [
    ['performance', labels.performance || '查看业绩与财务数据', '业绩表、音浪、主播每日业绩、团每日汇总'],
    ['fans', labels.fans || '查看粉丝明细', '粉丝名单、贡献值、首次送礼、返场复送、潜力粉丝、大额用户'],
    ['anchor_support', labels.anchor_support || '查看扶持与审批数据', '扶持档位、扶持金额、45/60 天研判、待审批周期'],
  ];
  const mask = modal(`<h3>权限管理 · ${esc(user.name)}（运营）</h3>
    <form id="user-permission-form">
      <div class="alert alert-info">基础权限默认开启：团队资料、单日场次、单场流量、主播档案；团队范围固定为本人负责的团。</div>
      ${rows.map(([key, label, desc]) => `<div class="card" style="box-shadow:none;border:1px solid var(--border);padding:12px;margin-bottom:10px">
        <label style="display:flex;align-items:center;gap:10px;cursor:pointer">
          <input type="checkbox" id="user-perm-${key}" ${data.permissions[key] ? 'checked' : ''} style="width:18px;height:18px" />
          <span><strong>${esc(label)}</strong><span class="muted small" style="display:block">${esc(desc)}</span></span>
        </label>
      </div>`).join('')}
      <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
    </form>`, true);
  closeOn(mask, '[data-close]');
  mask.querySelector('#user-permission-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      const payload = {};
      for (const [key] of rows) payload[key] = mask.querySelector(`#user-perm-${key}`).checked;
      await api(`/api/admin/users/${user.user_id}/sensitive-permissions`, {
        method: 'PUT', body: payload,
      });
      mask.remove();
      toast('权限已保存', 'success');
    } catch (err) { toast(err.message, 'error'); }
  });
}

// ---------------------------------------------------------------- notifications
async function renderNotificationSettings(main) {
  const [data, chats] = await Promise.all([
    api('/api/admin/notification-settings'),
    api('/api/admin/feishu/chats').catch(() => null),
  ]);
  const chatList = Array.isArray(chats) ? chats : [];
  const useSelect = chatList.length > 0;
  const current = data.chat_id || '';
  const threshold = data.celebration_threshold == null ? 300000 : data.celebration_threshold;
  const items = chatList.map((c) => ({ value: c.chat_id, label: `${c.name}（${c.chat_id}）` }));
  if (current && !items.some((item) => item.value === current)) {
    items.unshift({ value: current, label: data.chat_name || current });
  }
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 通知设置</div><h2>通知设置</h2></div></div>
    <div class="card">
      <form id="notification-form" style="display:flex;flex-direction:column;gap:14px;max-width:480px">
        <div class="field" style="margin-bottom:0">
          <label>通知群</label>
          ${useSelect
            ? `<select id="notification-chat">${options(items, current, '请选择通知群')}</select>`
            : `<input id="notification-chat-id" type="text" value="${esc(current)}" placeholder="输入群 chat_id（oc_xxx）" />`}
          <div class="hint">用于接收缺报提醒和业绩喜报</div>
        </div>
        <div class="field" style="margin-bottom:0">
          <label>喜报阈值（音浪）</label>
          <input id="notification-threshold" type="number" min="0" step="1000" value="${esc(threshold)}" />
          <div class="hint">单日总音浪超过该值时发送喜报，默认 300000</div>
        </div>
        <div><button class="btn btn-primary" type="submit">保存</button></div>
      </form>
    </div>`;
  main.querySelector('#notification-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const select = main.querySelector('#notification-chat');
    const input = main.querySelector('#notification-chat-id');
    const chatId = select ? select.value : (input ? input.value.trim() : '');
    if (!chatId) { toast('请选择通知群', 'error'); return; }
    const thresholdValue = Number(main.querySelector('#notification-threshold').value);
    if (!Number.isFinite(thresholdValue) || thresholdValue < 0) {
      toast('请输入有效的喜报阈值', 'error');
      return;
    }
    const selectedChat = chatList.find((c) => c.chat_id === chatId);
    try {
      await api('/api/admin/notification-settings', {
        method: 'PUT',
        body: {
          chat_id: chatId,
          chat_name: selectedChat ? selectedChat.name : null,
          celebration_threshold: Math.round(thresholdValue),
        },
      });
      toast('已保存', 'success');
      renderNotificationSettings(main);
    } catch (err) { toast(err.message, 'error'); }
  });
}

// ---------------------------------------------------------------- audit
async function renderAudit(main) {
  const logs = await api('/api/admin/audit-logs?limit=200');
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 审计日志</div><h2>审计日志</h2></div></div>
    <div class="card"><div class="table-wrap"><table>
      <thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>数据集</th><th>对象</th><th>结果</th><th>详情</th></tr></thead>
      <tbody>${logs.length ? logs.map((l) => `<tr>
        <td class="muted small">${esc(l.created_at || '')}</td>
        <td>${esc(l.actor_name || l.actor_id || '系统')}</td>
        <td>${esc(l.action)}</td><td>${esc(l.dataset || '—')}</td>
        <td>${esc(l.resource_type || '')} ${esc(l.resource_id || '')}</td>
        <td><span class="tag ${l.decision === 'allow' ? 'tag-green' : 'tag-red'}">${esc(l.decision)}</span></td>
        <td><details><summary class="btn-link">查看</summary><pre class="detail">${esc(JSON.stringify(l.detail, null, 2))}</pre></details></td>
      </tr>`).join('') : '<tr><td colspan="7"><div class="empty">暂无审计日志</div></td></tr>'}</tbody></table></div></div>`;
}

// ---------------------------------------------------------------- init
async function refresh() {
  if (!state.me) { await renderLogin(); return; }
  if (state.me.kind === 'platform_admin') { await renderPlatform(); return; }
  await renderShell();
}

async function init() {
  try {
    state.config = await api('/api/auth/config');
  } catch (err) {
    app.innerHTML = `<div class="loading">加载失败：${esc(err.message)}</div>`;
    return;
  }
  try {
    const me = await api('/api/auth/me');
    state.me = me;
    state.csrf = me.csrf_token || '';
  } catch (err) {
    state.me = null;
  }
  await refresh();
}

init();
