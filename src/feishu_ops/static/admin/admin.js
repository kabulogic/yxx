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
  permissionsMeta: null,
  selectedUserId: null,
  selectedTeamId: null,
};

const app = document.getElementById('app');
const esc = (value) => String(value == null ? '' : value)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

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
  if (params.get('error')) notice = `<div class="alert alert-error">登录或绑定失败：${esc(params.get('error'))}</div>`;
  if (params.get('bound')) notice = '<div class="alert alert-info">飞书账号绑定成功。</div>';
  const cfg = state.config || { platform_login: false, dev_login: false, feishu_oauth: false };
  app.innerHTML = `
    <div class="login-page">
      <div class="login-card">
        <h1>飞书运营后台</h1>
        <div class="sub">公司、团队、主播与权限管理</div>
        ${notice}
        ${cfg.feishu_oauth ? `<a class="btn btn-primary" style="display:block;text-align:center;padding:10px" href="/api/auth/feishu/authorize">飞书授权登录</a>
          <div class="hint" style="margin-top:8px;color:#646a73;font-size:12px">${cfg.auto_provision
            ? '首次使用飞书登录会自动识别公司；新公司会自动创建并把你设为总监。已由总监录入的员工，用与后台录入一致的姓名即可自动绑定。'
            : '未绑定飞书账号？请联系本公司总监在后台生成绑定链接。'}</div>` : ''}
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
        <div class="brand">飞书运营后台 · 平台管理</div>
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
      <button class="btn btn-primary" id="create-tenant-btn">+ 新建公司</button></div>
    <div class="card"><div class="table-wrap">
      <table><thead><tr><th>公司</th><th>tenant_key</th><th>总监</th><th>总监飞书</th><th>用户数</th><th>状态</th><th>创建时间</th><th>操作</th></tr></thead>
      <tbody>${tenants.length ? tenants.map((t) => `<tr>
        <td>${esc(t.name)}</td><td class="mono">${esc(t.tenant_key)}</td>
        <td>${esc(t.director_name || '—')}</td>
        <td>${t.director_bound ? '<span class="tag tag-green">已绑定</span>' : '<span class="tag tag-orange">未绑定</span>'}</td>
        <td>${t.user_count}</td>
        <td><span class="tag ${t.status === 'active' ? 'tag-green' : 'tag-orange'}">${esc(t.status)}</span></td>
        <td class="muted small">${esc(t.created_at || '')}</td>
        <td>${t.director_user_id ? `<button class="btn-link" data-platform-bind="${esc(t.tenant_key)}">生成总监绑定链接</button>` : '—'}</td></tr>`).join('') : '<tr><td colspan="8"><div class="empty">还没有公司，点击右上角新建</div></td></tr>'}</tbody></table>
    </div></div>`;
  main.querySelectorAll('[data-platform-bind]').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      const data = await api(`/api/platform/tenants/${btn.dataset.platformBind}/director/bind-link`, { method: 'POST' });
      const mask = modal(`<h3>总监飞书绑定链接</h3>
        <p class="muted">把链接发给总监，15 分钟内用飞书授权后自动绑定并登录。</p>
        <pre class="detail">${esc(data.url)}</pre>
        <div class="modal-foot"><button class="btn" data-close>关闭</button><button class="btn btn-primary" data-copy="${esc(data.url)}">复制链接</button></div>`, true);
      closeOn(mask, '[data-close]');
      bindCopy(mask);
    } catch (err) { toast(err.message, 'error'); }
  }));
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
    ['dashboard', '工作台'], ['teams', '团队管理'], ['anchors', '主播管理'],
  ];
  if (state.me.role === 'director') items.push(['users', '用户管理']);
  items.push(['permissions', '权限管理']);
  if (state.me.role === 'director') items.push(['audit', '审计日志']);
  return items;
}

async function renderShell() {
  app.innerHTML = `
    <div class="shell">
      <div class="topbar">
        <div class="brand">飞书运营后台</div>
        <div class="topbar-right">
          <span>公司：<strong>${esc(state.me.tenant_name || state.me.tenant_key)}</strong></span>
          <span>${esc(state.me.name)}（${state.me.role === 'director' ? '总监' : '运营'}）</span>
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
  sidebar.innerHTML = navItems().map(([key, label]) => `<button class="nav-item${state.view === key ? ' active' : ''}" data-view="${key}">${esc(label)}</button>`).join('');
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
    else if (state.view === 'permissions') await renderPermissions(main);
    else if (state.view === 'audit') await renderAudit(main);
    else await renderDashboard(main);
  } catch (err) {
    main.innerHTML = `<div class="card"><div class="alert alert-error">${esc(err.message)}</div></div>`;
  }
}

// ---------------------------------------------------------------- dashboard
async function renderDashboard(main) {
  const [teams, anchors, pending, users] = await Promise.all([
    api('/api/admin/teams'),
    api('/api/admin/anchors'),
    api('/api/admin/anchor-mappings/pending'),
    api('/api/admin/users').catch(() => []),
  ]);
  const unbound = users.filter((u) => !u.feishu_bound).length;
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 工作台</div><h2>工作台</h2></div></div>
    <div class="stat-grid">
      <div class="stat" data-go="teams"><div class="num">${teams.length}</div><div class="label">团队</div></div>
      <div class="stat" data-go="anchors"><div class="num">${anchors.length}</div><div class="label">主播</div></div>
      <div class="stat" data-go="anchors"><div class="num">${pending.length}</div><div class="label">待确认映射</div></div>
      <div class="stat" data-go="${state.me.role === 'director' ? 'users' : 'permissions'}"><div class="num">${unbound}</div><div class="label">未绑定飞书用户</div></div>
    </div>
    <div class="card">
      <h3 style="margin-top:0">快捷操作</h3>
      <div class="actions">
        ${state.me.role === 'director' ? '<button class="btn" data-go="users">新增用户</button><button class="btn" data-go="teams">新增团队</button><button class="btn" data-go="anchors">新增主播</button>' : ''}
        <button class="btn" data-go="anchors">处理待确认映射</button>
      </div>
    </div>`;
  main.querySelectorAll('[data-go]').forEach((el) => el.addEventListener('click', () => {
    state.view = el.dataset.go;
    renderShell();
  }));
}

// ---------------------------------------------------------------- users
function userFormHtml(user, directors, isEdit) {
  return `
    ${formField('姓名', `<input id="user-name" type="text" value="${esc(user ? user.name : '')}" />`, true)}
    ${formField('角色', `<select id="user-role"${isEdit && user.user_id === state.me.user_id ? ' disabled' : ''}><option value="operator"${!isEdit || user.role === 'operator' ? ' selected' : ''}>运营</option><option value="director"${isEdit && user.role === 'director' ? ' selected' : ''}>总监</option></select>`, true, isEdit && user.user_id === state.me.user_id ? '不能修改自己的角色' : '总监也可以指定其他人为总监')}
    ${formField('所属总监', `<div id="user-manager-field"><select id="user-manager">${options(directors.map((d) => ({ value: d.user_id, label: d.name })), user ? user.manager_id : (directors[0] && directors[0].user_id))}</select></div>`, false, '运营必须归属一位总监；总监不需要')}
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
  const directors = users.filter((u) => u.role === 'director');
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 用户管理</div><h2>用户管理</h2></div>
      <button class="btn btn-primary" id="create-user-btn">+ 新增用户</button></div>
    <div class="card"><div class="table-wrap"><table>
      <thead><tr><th>姓名</th><th>角色</th><th>所属总监</th><th>负责团</th><th>飞书账号</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>${users.map((u) => {
        const manager = users.find((x) => x.user_id === u.manager_id);
        return `<tr>
          <td>${esc(u.name)}</td>
          <td><span class="tag ${u.role === 'director' ? 'tag-blue' : ''}">${u.role === 'director' ? '总监' : '运营'}</span></td>
          <td>${esc(manager ? manager.name : (u.role === 'director' ? '—' : '未设置'))}</td>
          <td>${u.managed_teams.length ? u.managed_teams.map((t) => `<span class="chip">${esc(t.name)}</span>`).join(' ') : '<span class="muted">—</span>'}</td>
          <td>${u.feishu_bound ? `<span class="mono">${esc((u.feishu_open_id || '').slice(0, 8))}***</span>` : '<span class="tag tag-orange">未绑定</span>'}</td>
          <td><span class="tag ${u.status === 'active' ? 'tag-green' : 'tag-red'}">${u.status === 'active' ? '启用' : '停用'}</span></td>
          <td><div class="actions">
            <button class="btn-link" data-edit-user="${esc(u.user_id)}">编辑</button>
            ${u.role !== 'director' ? `<button class="btn-link" data-bind-user="${esc(u.user_id)}">绑定飞书</button>` : ''}
            ${u.feishu_bound ? `<button class="btn-link" data-unbind-user="${esc(u.user_id)}">解绑</button>` : ''}
            ${u.role !== 'director' && u.user_id !== state.me.user_id ? `<button class="btn-link" data-delete-user="${esc(u.user_id)}">删除</button>` : ''}
          </div></td></tr>`;
      }).join('')}</tbody></table></div>
      ${users.length ? '' : '<div class="empty">还没有用户</div>'}</div>`;

  const openUserForm = (user) => {
    const mask = modal(`<div class="drawer-head"><h3>${user ? '编辑用户' : '新增用户'}</h3><button class="close-btn" data-close>×</button></div>
      <form id="user-form" style="display:flex;flex-direction:column;height:100%">
        <div class="drawer-body">${userFormHtml(user, directors, !!user)}</div>
        <div class="drawer-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
      </form>`);
    closeOn(mask, '[data-close]');
    const pickBtn = mask.querySelector('#pick-feishu-btn');
    if (pickBtn) pickBtn.addEventListener('click', () => openFeishuPicker(mask));
    const roleSelectEl = mask.querySelector('#user-role');
    const managerField = mask.querySelector('#user-manager-field');
    const syncManagerVisibility = () => {
      if (managerField) managerField.style.display = roleSelectEl && roleSelectEl.value === 'director' ? 'none' : '';
    };
    if (roleSelectEl) roleSelectEl.addEventListener('change', syncManagerVisibility);
    syncManagerVisibility();
    mask.querySelector('#user-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const role = roleSelectEl ? roleSelectEl.value : 'operator';
      const payload = {
        name: mask.querySelector('#user-name').value.trim(),
        feishu_open_id: mask.querySelector('#user-openid').value.trim() || null,
      };
      if (roleSelectEl) payload.role = role;
      if (role === 'operator') {
        const managerSelect = mask.querySelector('#user-manager');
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
  main.querySelectorAll('[data-edit-user]').forEach((btn) => btn.addEventListener('click', () => openUserForm(users.find((u) => u.user_id === btn.dataset.editUser))));
  main.querySelectorAll('[data-bind-user]').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      const data = await api(`/api/admin/users/${btn.dataset.bindUser}/bind-link`, { method: 'POST' });
      const mask = modal(`<h3>飞书绑定链接</h3>
        <p class="muted">把下面的链接发给该用户，链接 15 分钟内有效；对方用飞书授权后自动绑定。</p>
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
      toast('用户已删除', 'success');
      renderUsers(main);
    } catch (err) { toast(err.message, 'error'); }
  }));
}

// ---------------------------------------------------------------- teams
function teamFormHtml(team, users, chats = [], chatError = '') {
  const operators = users.filter((u) => u.role === 'operator' && u.status === 'active');
  const noOperators = operators.length === 0;
  const currentChat = team ? team.reminder_chat_id || '' : '';
  const chatOptions = chats.map((c) => ({ value: c.chat_id, label: `${c.name}（${c.chat_id}）` }));
  if (currentChat && !chatOptions.some((c) => c.value === currentChat)) {
    chatOptions.unshift({ value: currentChat, label: `当前：${currentChat}` });
  }
  const chatField = chats.length
    ? formField('推送群', `<select id="team-chat">${options(chatOptions, currentChat, '不绑定')}</select>`, false, '来自机器人所在的飞书群')
    : formField('推送群 chat_id', `<input id="team-chat" type="text" value="${esc(currentChat)}" placeholder="可稍后在团队详情用群列表绑定" />`, false, chatError ? '读取群列表失败，可手工填写 chat_id' : '机器人还没有加入任何群，可手动填写或稍后绑定');
  return `
    ${noOperators ? '<div class="alert alert-warn">还没有可选的运营负责人。请先到【用户管理】新增运营（录入姓名），再回来编辑团队选择负责人。</div>' : ''}
    ${chatError ? `<div class="alert alert-warn">读取飞书群列表失败：${esc(chatError)}</div>` : ''}
    ${formField('团名', `<input id="team-name" type="text" value="${esc(team ? team.name : '')}" />`, true)}
    ${formField('负责人', `<select id="team-owner"${noOperators ? ' disabled' : ''}>${options(operators.map((u) => ({ value: u.user_id, label: u.name })), team ? team.owner_operator_id : '', '请选择负责人')}</select>`, true, noOperators ? '需要先创建运营人员' : '一个团只能有一个负责人（运营）')}
    ${formField('别名（逗号分隔）', `<input id="team-aliases" type="text" value="${esc(team ? (team.aliases || []).join('，') : '')}" placeholder="258-X，半糖-X" />`, false, '用于匹配 XLSX/素材中的团名')}
    ${formField('保底音浪', `<input id="team-guarantee" type="number" min="0" value="${team && team.guarantee_sound_waves != null ? team.guarantee_sound_waves : ''}" />`)}
    ${chatField}
    ${formField('状态', `<select id="team-active"><option value="true"${!team || team.active ? ' selected' : ''}>启用</option><option value="false"${team && !team.active ? ' selected' : ''}>停用</option></select>`)}
  `;
}

function parseAliases(text) {
  return text.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
}

async function renderTeams(main) {
  const [teams, users] = await Promise.all([
    api('/api/admin/teams'),
    state.me.role === 'director' ? api('/api/admin/users') : Promise.resolve([]),
  ]);
  state.teams = teams;
  const canEdit = state.me.role === 'director';
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 团队管理</div><h2>团队管理</h2></div>
      ${canEdit ? '<button class="btn btn-primary" id="create-team-btn">+ 新增团队</button>' : ''}</div>
    <div class="card"><div class="table-wrap"><table>
      <thead><tr><th>团名</th><th>别名</th><th>负责人</th><th>飞书群</th><th>主播数</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>${teams.map((t) => `<tr>
        <td>${esc(t.name)}</td>
        <td>${(t.aliases || []).map((a) => `<span class="chip">${esc(a)}</span>`).join(' ') || '<span class="muted">—</span>'}</td>
        <td>${esc(t.owner_operator_name || '未分配')}</td>
        <td>${t.reminder_chat_id ? `<span class="mono">${esc(t.reminder_chat_id)}</span>` : '<span class="muted">未绑定</span>'}</td>
        <td>${t.anchor_count == null ? '—' : t.anchor_count}</td>
        <td><span class="tag ${t.active ? 'tag-green' : 'tag-orange'}">${t.active ? '启用' : '停用'}</span></td>
        <td><div class="actions"><button class="btn-link" data-team-detail="${esc(t.team_id)}">详情</button>${canEdit ? `<button class="btn-link" data-team-edit="${esc(t.team_id)}">编辑</button>` : ''}</div></td>
      </tr>`).join('')}</tbody></table></div>
      ${teams.length ? '' : '<div class="empty">还没有团队</div>'}</div>`;

  const openTeamForm = async (team) => {
    let chats = [];
    let chatError = '';
    try { chats = await api('/api/admin/feishu/chats'); } catch (err) { chatError = err.message; }
    const mask = modal(`<div class="drawer-head"><h3>${team ? '编辑团队' : '新增团队'}</h3><button class="close-btn" data-close>×</button></div>
      <form id="team-form" style="display:flex;flex-direction:column;height:100%">
        <div class="drawer-body">${teamFormHtml(team, users, chats, chatError)}</div>
        <div class="drawer-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
      </form>`);
    closeOn(mask, '[data-close]');
    mask.querySelector('#team-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const ownerId = mask.querySelector('#team-owner').value;
      if (!ownerId) { toast('请先选择负责人；如果没有运营，请到【用户管理】新增运营', 'error'); return; }
      const payload = {
        name: mask.querySelector('#team-name').value.trim(),
        owner_operator_id: ownerId,
        aliases: parseAliases(mask.querySelector('#team-aliases').value),
        guarantee_sound_waves: mask.querySelector('#team-guarantee').value ? Number(mask.querySelector('#team-guarantee').value) : null,
        reminder_chat_id: mask.querySelector('#team-chat').value.trim() || null,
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
    document.getElementById('create-team-btn').addEventListener('click', () => openTeamForm(null));
    main.querySelectorAll('[data-team-edit]').forEach((btn) => btn.addEventListener('click', () => openTeamForm(teams.find((t) => t.team_id === btn.dataset.teamEdit))));
  }
  main.querySelectorAll('[data-team-detail]').forEach((btn) => btn.addEventListener('click', () => {
    state.selectedTeamId = btn.dataset.teamDetail;
    state.view = 'team-detail';
    renderShell();
  }));
}

async function renderTeamDetail(main) {
  const teamId = state.selectedTeamId;
  if (!teamId) { state.view = 'teams'; return renderView(); }
  const team = await api(`/api/admin/teams/${teamId}`);
  const canEdit = state.me.role === 'director';
  const allAnchors = canEdit ? await api('/api/admin/anchors') : [];
  main.innerHTML = `
    <div class="page-head">
      <div><div class="breadcrumb"><button class="btn-link" id="back-teams">团队管理</button> / ${esc(team.name)}</div><h2>${esc(team.name)}</h2></div>
      <div class="actions">${canEdit ? `<button class="btn" id="edit-team-btn">编辑团队</button><button class="btn" id="bind-chat-btn">绑定飞书群</button>` : ''}</div>
    </div>
    <div class="card">
      <div class="stat-grid" style="margin-bottom:0">
        <div><div class="muted small">负责人</div><div>${esc(team.owner_operator_name || '未分配')}</div></div>
        <div><div class="muted small">别名</div><div>${(team.aliases || []).map((a) => `<span class="chip">${esc(a)}</span>`).join(' ') || '—'}</div></div>
        <div><div class="muted small">保底音浪</div><div>${team.guarantee_sound_waves == null ? '—' : team.guarantee_sound_waves}</div></div>
        <div><div class="muted small">推送群</div><div class="mono">${esc(team.reminder_chat_id || '未绑定')}</div></div>
      </div>
    </div>
    <div class="card">
      <div class="page-head" style="margin-bottom:10px"><h3 style="margin:0">团内主播（${team.anchors.length}）</h3>
        ${canEdit ? '<button class="btn btn-primary btn-small" id="add-team-anchor-btn">+ 添加主播</button>' : ''}</div>
      <div class="table-wrap"><table>
        <thead><tr><th>主播</th><th>首播日期</th><th>加入日期</th><th>离开日期</th><th>在团</th>${canEdit ? '<th>操作</th>' : ''}</tr></thead>
        <tbody>${team.anchors.length ? team.anchors.map((a) => `<tr>
          <td>${esc(a.stage_name)}${a.real_name ? `<span class="muted small">（${esc(a.real_name)}）</span>` : ''}</td>
          <td>${a.first_live_date ? esc(a.first_live_date) : '<span class="tag tag-orange">待补齐</span>'}</td>
          <td>${esc(a.joined_at || '')}</td><td>${esc(a.left_at || '—')}</td>
          <td>${a.is_active ? '<span class="tag tag-green">在团</span>' : '<span class="tag">已离团</span>'}</td>
          ${canEdit ? `<td><div class="actions"><button class="btn-link" data-edit-ta="${esc(a.anchor_id)}">编辑</button>${a.is_active ? `<button class="btn-link" data-remove-ta="${esc(a.anchor_id)}">移除</button>` : ''}</div></td>` : ''}
        </tr>`).join('') : `<tr><td colspan="${canEdit ? 6 : 5}"><div class="empty">还没有主播</div></td></tr>`}</tbody>
      </table></div>
    </div>`;

  document.getElementById('back-teams').addEventListener('click', () => { state.view = 'teams'; renderShell(); });
  if (canEdit) {
    document.getElementById('edit-team-btn').addEventListener('click', async () => {
      const users = await api('/api/admin/users');
      let chats = [];
      let chatError = '';
      try { chats = await api('/api/admin/feishu/chats'); } catch (err) { chatError = err.message; }
      const mask = modal(`<div class="drawer-head"><h3>编辑团队</h3><button class="close-btn" data-close>×</button></div>
        <form id="team-form" style="display:flex;flex-direction:column;height:100%">
          <div class="drawer-body">${teamFormHtml(team, users, chats, chatError)}</div>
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
            owner_operator_id: ownerId,
            aliases: parseAliases(mask.querySelector('#team-aliases').value),
            guarantee_sound_waves: mask.querySelector('#team-guarantee').value ? Number(mask.querySelector('#team-guarantee').value) : null,
            reminder_chat_id: mask.querySelector('#team-chat').value.trim() || null,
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
          ${formField('该团首播日期', '<input id="ta-first-live" type="date" />', false, '不填会标记为待补齐，不参与 30/45/60 天研判')}
          ${formField('加入日期', '<input id="ta-joined" type="date" value="' + new Date().toISOString().slice(0, 10) + '" />')}
          <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
        </form>`, true);
      closeOn(mask, '[data-close]');
      mask.querySelector('#ta-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        try {
          await api(`/api/admin/teams/${teamId}/anchor`, { method: 'POST', body: {
            anchor_id: mask.querySelector('#ta-anchor').value,
            first_live_date: mask.querySelector('#ta-first-live').value || null,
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
      const mask = modal(`<h3>编辑团-主播关系</h3>
        <form id="ta-edit-form">
          ${formField('首播日期', `<input id="ta-first-live" type="date" value="${esc(anchor.first_live_date || '')}" />`)}
          ${formField('加入日期', `<input id="ta-joined" type="date" value="${esc(anchor.joined_at || '')}" />`)}
          ${formField('离开日期', `<input id="ta-left" type="date" value="${esc(anchor.left_at || '')}" />`)}
          <div class="field"><label>是否在团</label><select id="ta-active"><option value="true"${anchor.is_active ? ' selected' : ''}>是</option><option value="false"${!anchor.is_active ? ' selected' : ''}>否</option></select></div>
          <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
        </form>`, true);
      closeOn(mask, '[data-close]');
      mask.querySelector('#ta-edit-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        try {
          await api(`/api/admin/teams/${teamId}/anchor/${anchor.anchor_id}`, { method: 'PATCH', body: {
            first_live_date: mask.querySelector('#ta-first-live').value || null,
            joined_at: mask.querySelector('#ta-joined').value || null,
            left_at: mask.querySelector('#ta-left').value || null,
            is_active: mask.querySelector('#ta-active').value === 'true',
          }});
          mask.remove();
          toast('保存成功', 'success');
          renderView();
        } catch (err) { toast(err.message, 'error'); }
      });
    }));
    main.querySelectorAll('[data-remove-ta]').forEach((btn) => btn.addEventListener('click', async () => {
      if (!window.confirm('确认将该主播移出该团？历史数据会保留。')) return;
      try {
        await api(`/api/admin/teams/${teamId}/anchor/${btn.dataset.removeTa}`, { method: 'PATCH', body: {
          is_active: false, left_at: new Date().toISOString().slice(0, 10),
        }});
        toast('已移出', 'success');
        renderView();
      } catch (err) { toast(err.message, 'error'); }
    }));
    document.getElementById('bind-chat-btn').addEventListener('click', async () => {
      let chats = [];
      let chatError = '';
      try { chats = await api('/api/admin/feishu/chats'); } catch (err) { chatError = err.message; }
      const mask = modal(`<h3>绑定飞书群到 ${esc(team.name)}</h3>
        ${chatError ? `<div class="alert alert-warn">${esc(chatError)}<br/>可手工填写 chat_id。</div>` : ''}
        <form id="chat-form">
          ${chats.length ? formField('选择机器人所在的群', `<select id="chat-select">${options(chats.map((c) => ({ value: c.chat_id, label: `${c.name}（${c.chat_id}）` })), team.reminder_chat_id)}</select>`) : ''}
          ${formField('chat_id', `<input id="chat-id" type="text" value="${esc(team.reminder_chat_id || '')}" placeholder="oc_xxx" />`, !chats.length)}
          <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">绑定</button></div>
        </form>`, true);
      closeOn(mask, '[data-close]');
      mask.querySelector('#chat-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        const select = mask.querySelector('#chat-select');
        const chatId = select && select.value ? select.value : mask.querySelector('#chat-id').value.trim();
        try {
          await api(`/api/admin/teams/${teamId}/bind-chat`, { method: 'POST', body: { chat_id: chatId } });
          mask.remove();
          toast('已绑定', 'success');
          renderView();
        } catch (err) { toast(err.message, 'error'); }
      });
    });
  }
}

// ---------------------------------------------------------------- anchors
function anchorFormHtml(anchor) {
  return `
    ${formField('艺名', `<input id="anchor-stage" type="text" value="${esc(anchor ? anchor.stage_name : '')}" />`, true)}
    ${formField('真实姓名', `<input id="anchor-real" type="text" value="${esc(anchor ? anchor.real_name || '' : '')}" />`)}
    ${formField('别名 / XLSX 列名（逗号分隔）', `<input id="anchor-aliases" type="text" value="${esc(anchor ? (anchor.aliases || []).join('，') : '')}" placeholder="苏星（沉星）" />`, false, '上传 XLSX 时用它自动匹配主播')}
    ${formField('状态', `<select id="anchor-status"><option value="trial"${!anchor || anchor.status === 'trial' ? ' selected' : ''}>试播</option><option value="active"${anchor && anchor.status === 'active' ? ' selected' : ''}>在播</option><option value="suspended"${anchor && anchor.status === 'suspended' ? ' selected' : ''}>停播</option><option value="terminated"${anchor && anchor.status === 'terminated' ? ' selected' : ''}>解约</option></select>`)}
  `;
}

async function renderAnchors(main, tab = 'anchors') {
  const [anchors, pending, teams] = await Promise.all([
    api('/api/admin/anchors'),
    api('/api/admin/anchor-mappings/pending').catch(() => []),
    api('/api/admin/teams'),
  ]);
  state.anchors = anchors;
  state.pending = pending;
  const canEdit = state.me.role === 'director';
  const canConfirm = state.me.role === 'director';
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 主播管理</div><h2>主播管理</h2></div>
      ${canEdit && tab === 'anchors' ? '<button class="btn btn-primary" id="create-anchor-btn">+ 新增主播</button>' : ''}</div>
    <div class="tabs">
      <button class="tab${tab === 'anchors' ? ' active' : ''}" data-tab="anchors">主播档案</button>
      <button class="tab${tab === 'pending' ? ' active' : ''}" data-tab="pending">待确认映射${pending.length ? `（${pending.length}）` : ''}</button>
    </div>
    <div id="anchor-tab-body"></div>`;
  main.querySelectorAll('[data-tab]').forEach((btn) => btn.addEventListener('click', () => renderAnchors(main, btn.dataset.tab)));
  const body = document.getElementById('anchor-tab-body');
  if (tab === 'anchors') {
    body.innerHTML = `<div class="card"><div class="table-wrap"><table>
      <thead><tr><th>艺名</th><th>真实姓名</th><th>别名 / XLSX 列名</th><th>所属团</th><th>状态</th>${canEdit ? '<th>操作</th>' : ''}</tr></thead>
      <tbody>${anchors.length ? anchors.map((a) => `<tr>
        <td>${esc(a.stage_name)}</td><td>${esc(a.real_name || '—')}</td>
        <td>${(a.aliases || []).map((x) => `<span class="chip">${esc(x)}</span>`).join(' ') || '<span class="muted">—</span>'}</td>
        <td>${(a.teams || []).map((t) => `<span class="chip">${esc(t.name)}${t.first_live_date ? `（${esc(t.first_live_date)}）` : '（首播待补）'}</span>`).join(' ') || '<span class="muted">—</span>'}</td>
        <td><span class="tag ${a.status === 'active' ? 'tag-green' : a.status === 'trial' ? 'tag-blue' : a.status === 'suspended' ? 'tag-orange' : 'tag-red'}">${a.status === 'active' ? '在播' : a.status === 'trial' ? '试播' : a.status === 'suspended' ? '停播' : '解约'}</span></td>
        ${canEdit ? `<td><button class="btn-link" data-edit-anchor="${esc(a.anchor_id)}">编辑</button></td>` : ''}
      </tr>`).join('') : `<tr><td colspan="${canEdit ? 6 : 5}"><div class="empty">还没有主播</div></td></tr>`}</tbody></table></div></div>`;
    if (canEdit) {
      document.getElementById('create-anchor-btn').addEventListener('click', () => openAnchorForm(null));
      body.querySelectorAll('[data-edit-anchor]').forEach((btn) => btn.addEventListener('click', () => openAnchorForm(anchors.find((a) => a.anchor_id === btn.dataset.editAnchor))));
    }
    function openAnchorForm(anchor) {
      const mask = modal(`<div class="drawer-head"><h3>${anchor ? '编辑主播' : '新增主播'}</h3><button class="close-btn" data-close>×</button></div>
        <form id="anchor-form" style="display:flex;flex-direction:column;height:100%">
          <div class="drawer-body">${anchorFormHtml(anchor)}</div>
          <div class="drawer-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">保存</button></div>
        </form>`);
      closeOn(mask, '[data-close]');
      mask.querySelector('#anchor-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        const payload = {
          stage_name: mask.querySelector('#anchor-stage').value.trim(),
          real_name: mask.querySelector('#anchor-real').value.trim() || null,
          aliases: parseAliases(mask.querySelector('#anchor-aliases').value),
          status: mask.querySelector('#anchor-status').value,
        };
        try {
          if (anchor) await api(`/api/admin/anchors/${anchor.anchor_id}`, { method: 'PATCH', body: payload });
          else await api('/api/admin/anchors', { method: 'POST', body: payload });
          mask.remove();
          toast('保存成功', 'success');
          renderAnchors(main, 'anchors');
        } catch (err) { toast(err.message, 'error'); }
      });
    }
  } else {
    body.innerHTML = `<div class="card"><div class="table-wrap"><table>
      <thead><tr><th>团</th><th>日期</th><th>原始列名</th><th>音浪</th><th>操作</th></tr></thead>
      <tbody>${pending.length ? pending.map((p) => `<tr>
        <td>${esc(p.team_name)}</td><td>${esc(p.biz_date)}</td><td>${esc(p.anchor_raw_name)}</td><td>${p.wave}</td>
        <td><div class="actions">
          <button class="btn-link" data-confirm-mapping="${p.id}">选择主播</button>
          ${canEdit ? `<button class="btn-link" data-new-mapping="${p.id}">新建主播</button>` : ''}
        </div></td></tr>`).join('') : '<tr><td colspan="5"><div class="empty">暂无待确认映射</div></td></tr>'}</tbody></table></div></div>`;
    body.querySelectorAll('[data-confirm-mapping]').forEach((btn) => btn.addEventListener('click', () => {
      const row = pending.find((p) => String(p.id) === btn.dataset.confirmMapping);
      const mask = modal(`<h3>确认主播：${esc(row.anchor_raw_name)}</h3>
        <form id="mapping-form">
          ${formField('选择本团已有主播', `<select id="mapping-anchor">${options(anchors.map((a) => ({ value: a.anchor_id, label: `${a.stage_name}${a.real_name ? `（${a.real_name}）` : ''}` })), '', '请选择主播')}</select>`, true, '确认后会回填历史记录并把列名加入主播别名')}
          <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">确认映射</button></div>
        </form>`, true);
      closeOn(mask, '[data-close]');
      mask.querySelector('#mapping-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        try {
          await api('/api/admin/anchor-mappings/confirm', { method: 'POST', body: {
            team_id: row.team_id, anchor_raw_name: row.anchor_raw_name, anchor_id: mask.querySelector('#mapping-anchor').value,
          }});
          mask.remove();
          toast('映射已确认', 'success');
          renderAnchors(main, 'pending');
        } catch (err) { toast(err.message, 'error'); }
      });
    }));
    body.querySelectorAll('[data-new-mapping]').forEach((btn) => btn.addEventListener('click', () => {
      const row = pending.find((p) => String(p.id) === btn.dataset.newMapping);
      const mask = modal(`<h3>新建主播并映射</h3>
        <form id="mapping-new-form">
          ${formField('艺名', '<input id="map-stage" type="text" />', true)}
          ${formField('真实姓名', '<input id="map-real" type="text" />')}
          ${formField('表格列名', `<input type="text" value="${esc(row.anchor_raw_name)}" disabled />`)}
          <div class="modal-foot"><button type="button" class="btn" data-close>取消</button><button class="btn btn-primary" type="submit">创建并映射</button></div>
        </form>`, true);
      closeOn(mask, '[data-close]');
      mask.querySelector('#mapping-new-form').addEventListener('submit', async (event) => {
        event.preventDefault();
        try {
          await api('/api/admin/anchor-mappings/new-anchor', { method: 'POST', body: {
            team_id: row.team_id,
            anchor_raw_name: row.anchor_raw_name,
            stage_name: mask.querySelector('#map-stage').value.trim(),
            real_name: mask.querySelector('#map-real').value.trim() || null,
          }});
          mask.remove();
          toast('已新建并映射', 'success');
          renderAnchors(main, 'pending');
        } catch (err) { toast(err.message, 'error'); }
      });
    }));
  }
}

// ---------------------------------------------------------------- permissions
async function renderPermissions(main) {
  const [users, metas] = await Promise.all([
    api('/api/admin/users'),
    api('/api/admin/permissions/defaults'),
  ]);
  state.permissionsMeta = metas;
  const operators = users.filter((u) => u.role === 'operator');
  if (!state.selectedUserId) {
    state.selectedUserId = state.me.role === 'operator' ? state.me.user_id : (operators[0] && operators[0].user_id) || null;
  }
  const teams = await api('/api/admin/teams');
  main.innerHTML = `
    <div class="page-head"><div><div class="breadcrumb">首页 / 权限管理</div><h2>权限管理</h2></div></div>
    <div class="card">
      <div class="toolbar">
        <span class="muted">用户：</span>
        <select id="permission-user">${options(
          (state.me.role === 'director' ? [[state.me.user_id, `${state.me.name}（总监，全部权限）`]] : [])
            .concat(operators.map((u) => ({ value: u.user_id, label: `${u.name}（运营）` })))
            .map((x) => Array.isArray(x) ? { value: x[0], label: x[1] } : x),
          state.selectedUserId,
        )}</select>
      </div>
      <div id="permission-body" class="loading">加载中...</div>
    </div>`;
  document.getElementById('permission-user').addEventListener('change', (event) => {
    state.selectedUserId = event.target.value;
    loadPermissionBody(main, teams);
  });
  await loadPermissionBody(main, teams);
}

async function loadPermissionBody(main, teams) {
  const body = document.getElementById('permission-body');
  if (!state.selectedUserId) { body.innerHTML = '<div class="empty">暂无运营用户</div>'; return; }
  const data = await api(`/api/admin/users/${state.selectedUserId}/permissions`);
  const canEdit = state.me.role === 'director';
  const meta = state.permissionsMeta;
  const datasetOptions = meta.datasets.map((d) => ({ value: d, label: d }));
  const defaultHtml = data.director
    ? '<div class="alert alert-info">总监拥有本公司全部团队、全部数据集、全部动作的权限（隐含，不需要授权）。</div>'
    : `<div class="field"><label>角色默认权限（只读）</label>
        <div class="table-wrap"><table><thead><tr><th>数据集</th><th>动作</th><th>团队范围</th></tr></thead>
        <tbody>${Object.entries(data.defaults || {}).map(([ds, actions]) => `<tr><td>${esc(ds)}</td><td>${esc(actions.join(', '))}</td><td>自己负责的团</td></tr>`).join('')}</tbody></table></div></div>`;
  const grantsHtml = (data.grants || []).length ? `<div class="table-wrap"><table>
      <thead><tr><th>数据集</th><th>动作</th><th>团队范围</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>${data.grants.map((g) => `<tr>
        <td>${esc(g.dataset)}</td><td>${esc((g.actions || []).join(', '))}</td>
        <td>${g.team_scope_mode === 'owned' ? '自己负责的团' : g.team_scope_mode === 'all' ? '全部团' : `指定团：${(g.team_ids || []).map((id) => {
          const team = teams.find((t) => t.team_id === id); return team ? team.name : id;
        }).join('、')}`}</td>
        <td>${g.active ? '<span class="tag tag-green">启用</span>' : '<span class="tag">停用</span>'}</td>
        ${canEdit ? `<td><div class="actions"><button class="btn-link" data-toggle-grant="${esc(g.grant_id)}" data-active="${g.active}">${g.active ? '停用' : '启用'}</button><button class="btn-link" data-delete-grant="${esc(g.grant_id)}">删除</button></div></td>` : '<td>—</td>'}
      </tr>`).join('')}</tbody></table></div>` : '<div class="empty">暂无额外授权</div>';
  body.innerHTML = `
    ${defaultHtml}
    <div class="field"><label>额外授权</label>${grantsHtml}</div>
    ${canEdit && !data.director ? `<div class="card" style="box-shadow:none;border:1px solid var(--border);background:#fafbfc">
      <form id="grant-form">
        <div class="field-row">
          ${formField('数据集', `<select id="grant-dataset">${options(datasetOptions, 'fans')}</select>`, true)}
          ${formField('团队范围', `<select id="grant-scope"><option value="owned">自己负责的团</option><option value="teams">指定团</option><option value="all">全部团</option></select>`)}
        </div>
        <div class="field"><label>动作<span class="required">*</span></label>
          <div class="checkbox-list">${meta.actions.map((a) => `<label><input type="checkbox" class="grant-action" value="${esc(a)}" ${a === 'read' ? 'checked' : ''} />${esc(a)}</label>`).join('')}</div>
        </div>
        <div class="field" id="grant-teams-field" style="display:none"><label>指定团</label>
          <div class="checkbox-list">${teams.map((t) => `<label><input type="checkbox" class="grant-team" value="${esc(t.team_id)}" />${esc(t.name)}</label>`).join('') || '<span class="muted">暂无团队</span>'}</div>
        </div>
        <button class="btn btn-primary" type="submit">保存授权</button>
      </form></div>` : ''}
    ${!data.director ? `<div class="muted small">有效权限 = 角色默认权限 + 上述额外授权（任一命中即允许）；保存后立即生效。</div>` : ''}`;
  if (canEdit && !data.director) {
    const scope = body.querySelector('#grant-scope');
    scope.addEventListener('change', () => {
      body.querySelector('#grant-teams-field').style.display = scope.value === 'teams' ? '' : 'none';
    });
    body.querySelector('#grant-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const actions = Array.from(body.querySelectorAll('.grant-action:checked')).map((el) => el.value);
      const team_ids = Array.from(body.querySelectorAll('.grant-team:checked')).map((el) => el.value);
      try {
        await api(`/api/admin/users/${state.selectedUserId}/permissions`, { method: 'POST', body: {
          dataset: body.querySelector('#grant-dataset').value,
          actions,
          team_scope_mode: scope.value,
          team_ids,
        }});
        toast('授权已保存', 'success');
        await loadPermissionBody(main, teams);
      } catch (err) { toast(err.message, 'error'); }
    });
    body.querySelectorAll('[data-toggle-grant]').forEach((btn) => btn.addEventListener('click', async () => {
      try {
        await api(`/api/admin/permission-grants/${btn.dataset.toggleGrant}`, { method: 'PATCH', body: { active: btn.dataset.active !== 'true' } });
        toast('已更新', 'success');
        await loadPermissionBody(main, teams);
      } catch (err) { toast(err.message, 'error'); }
    }));
    body.querySelectorAll('[data-delete-grant]').forEach((btn) => btn.addEventListener('click', async () => {
      if (!window.confirm('确认删除该授权？')) return;
      try {
        await api(`/api/admin/permission-grants/${btn.dataset.deleteGrant}`, { method: 'DELETE' });
        toast('已删除', 'success');
        await loadPermissionBody(main, teams);
      } catch (err) { toast(err.message, 'error'); }
    }));
  }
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
