(function () {
  'use strict';
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  // ---- theme toggle (dark / light) ----
  $$('[data-theme-toggle]').forEach(function (b) {
    b.addEventListener('click', function () {
      var next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      try { localStorage.setItem('mp-theme', next); } catch (e) {}
    });
  });

  // ---- mobile navigation ----
  $$('[data-nav-toggle]').forEach(function (b) {
    b.addEventListener('click', function () { document.body.classList.toggle('nav-open'); });
  });

  // ---- toasts ----
  $$('.flash').forEach(function (f) {
    var close = function () { f.style.opacity = '0'; f.style.transform = 'translateY(-6px)'; setTimeout(function () { f.remove(); }, 220); };
    var x = f.querySelector('[data-close]');
    if (x) x.addEventListener('click', close);
    if (!f.classList.contains('error')) setTimeout(close, 6000);
  });

  // ---- confirmations ----
  $$('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      if (!window.confirm(form.getAttribute('data-confirm'))) e.preventDefault();
    });
  });
  $$('button[data-confirm]').forEach(function (b) {
    b.addEventListener('click', function (e) {
      if (!window.confirm(b.getAttribute('data-confirm'))) e.preventDefault();
    });
  });
  var bulk = document.getElementById('bulk');
  if (bulk) {
    var permDelete = bulk.querySelector('button[data-perm]');
    if (permDelete) permDelete.addEventListener('click', function (e) {
      if (!window.confirm('Ștergi definitiv mesajele selectate?')) e.preventDefault();
    });
  }

  // ---- switches that save immediately ----
  $$('[data-autosubmit]').forEach(function (cb) {
    cb.removeAttribute('onchange');
    cb.addEventListener('change', function () { cb.form.submit(); });
  });

  // ---- select all ----
  $$('[data-selectall]').forEach(function (cb) {
    cb.addEventListener('change', function () {
      var name = cb.getAttribute('data-selectall') || 'uid';
      $$('input[name=' + name + ']', cb.form || document).forEach(function (x) { x.checked = cb.checked; });
    });
  });

  // ---- back links ----
  $$('[data-back]').forEach(function (a) {
    a.addEventListener('click', function (e) { if (history.length > 1) { e.preventDefault(); history.back(); } });
  });

  // ---- password generator ----
  $$('[data-genpw]').forEach(function (b) {
    b.addEventListener('click', function () {
      var chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#%+=';
      var arr = new Uint32Array(14); window.crypto.getRandomValues(arr);
      var pw = ''; for (var i = 0; i < arr.length; i++) pw += chars[arr[i] % chars.length];
      var input = b.parentNode.querySelector('[data-pw]'); input.value = pw; input.focus(); input.select();
    });
  });

  // ---- click to copy ----
  $$('[data-copy]').forEach(function (el) {
    el.title = 'Click pentru copiere';
    el.addEventListener('click', function () {
      var t = el.textContent.trim();
      var done = function () { el.classList.add('copied'); setTimeout(function () { el.classList.remove('copied'); }, 900); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(t).then(done);
      else {
        var r = document.createRange(); r.selectNodeContents(el);
        var s = getSelection(); s.removeAllRanges(); s.addRange(r); document.execCommand('copy'); done();
      }
    });
  });

  // ---- live table filter ----
  $$('[data-filter]').forEach(function (inp) {
    var table = document.querySelector(inp.getAttribute('data-filter'));
    inp.addEventListener('input', function () {
      var v = inp.value.toLowerCase();
      $$('tbody tr', table).forEach(function (tr) { tr.style.display = tr.textContent.toLowerCase().indexOf(v) >= 0 ? '' : 'none'; });
    });
  });

  // ---- toggles ----
  $$('[data-toggle]').forEach(function (b) {
    b.addEventListener('click', function () { document.querySelector(b.getAttribute('data-toggle')).classList.toggle('hidden'); });
  });

  // ---- checkbox that dims a block of fields (auto-reply) ----
  $$('[data-toggles]').forEach(function (cb) {
    var target = document.querySelector(cb.getAttribute('data-toggles'));
    var sync = function () { if (target) target.classList.toggle('dim', !cb.checked); };
    cb.addEventListener('change', sync); sync();
  });

  // ---- attachments list in compose ----
  $$('[data-files]').forEach(function (inp) {
    inp.addEventListener('change', function () {
      var names = Array.prototype.map.call(inp.files, function (f) { return f.name; });
      var out = document.getElementById('filelist'); if (out) out.textContent = names.join(', ');
    });
  });

  // ---- caret on top for replies ----
  $$('[data-caret-top]').forEach(function (ta) {
    if (document.activeElement === ta) { ta.setSelectionRange(0, 0); ta.scrollTop = 0; }
  });

  // ---- lazy fragments (message origin panel) ----
  $$('[data-lazy]').forEach(function (box) {
    fetch(box.getAttribute('data-lazy'), { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw r; return r.text(); })
      .then(function (h) { box.innerHTML = h; })
      .catch(function () { box.innerHTML = ''; });
  });

  // ---- message body: the iframe grows with its content (no inner scrollbar) ----
  $$('iframe.body-frame').forEach(function (fr) {
    var fit = function () {
      try {
        var d = fr.contentDocument; if (!d || !d.body) return;
        var h = Math.min(Math.max(d.body.scrollHeight, d.documentElement.scrollHeight, 120), 60000);
        if (Math.abs(h - fr.offsetHeight) > 2) fr.style.height = h + 'px';
      } catch (e) { }
    };
    fr.addEventListener('load', function () {
      fit();
      try {
        var d = fr.contentDocument;
        if (window.ResizeObserver) new ResizeObserver(fit).observe(d.body);
        Array.prototype.forEach.call(d.images, function (im) { im.addEventListener('load', fit); });
        d.addEventListener('toggle', fit, true);
      } catch (e) { }
      var n = 0, t = setInterval(function () { fit(); if (++n > 16) clearInterval(t); }, 250);
    });
    fit();
  });

  // ---- live updates: unread counters, new messages, desktop notifications ----
  var shell = document.querySelector('[data-poll]');
  var list = document.getElementById('msglist');
  var baseTitle = document.title.replace(/^\(\d+\)\s*/, '').replace(/\s*\(\d+\)(?= · )/, '');
  var notifyBtn = document.querySelector('[data-notify]');
  if (notifyBtn && 'Notification' in window && Notification.permission === 'default') {
    notifyBtn.classList.remove('hidden');
    notifyBtn.addEventListener('click', function () {
      Notification.requestPermission().then(function () { notifyBtn.classList.add('hidden'); });
    });
  }
  var setBadge = function (a, n) {
    var b = a.querySelector('.badge');
    if (n > 0 && a.getAttribute('data-count') === '1') {
      if (!b) { b = document.createElement('span'); b.className = 'badge'; a.appendChild(b); }
      if (b.textContent !== String(n)) { b.textContent = n; b.classList.remove('pop'); void b.offsetWidth; b.classList.add('pop'); }
    } else if (b) { b.remove(); }
  };
  if (shell) {
    var busy = false, timer = null, fails = 0;
    var schedule = function () {
      clearTimeout(timer);
      timer = setTimeout(poll, document.visibilityState === 'visible' ? 4000 : 30000);
    };
    var poll = function () {
      if (busy) return schedule();
      busy = true;
      var url = shell.getAttribute('data-poll');
      if (list && !list.hasAttribute('data-frozen')) {
        url = list.getAttribute('data-live') + '&sig=' + encodeURIComponent(list.getAttribute('data-sig')) +
          '&since=' + encodeURIComponent(list.getAttribute('data-maxuid') || '0');
      }
      fetch(url, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
        .then(function (r) {
          if (r.status === 401) { location.href = location.pathname.replace(/[^/]*$/, '') + 'login'; throw 'auth'; }
          if (!r.ok) throw r; return r.json();
        })
        .then(function (d) {
          fails = 0;
          $$('.nav a[data-folder]').forEach(function (a) {
            var n = d.unseen[a.getAttribute('data-folder')];
            if (n !== undefined) setBadge(a, n);
          });
          document.title = (d.inbox ? '(' + d.inbox + ') ' : '') + baseTitle;
          if (list && d.html !== undefined) {
            var checked = $$('input[name=uid]:checked', list).map(function (c) { return c.value; });
            list.innerHTML = d.html;
            checked.forEach(function (v) { var c = list.querySelector('input[name=uid][value="' + v + '"]'); if (c) c.checked = true; });
            list.setAttribute('data-sig', d.sig);
            list.setAttribute('data-maxuid', d.maxuid);
            $$('[data-total]').forEach(function (t) { t.textContent = d.total; });
            if (d['new'] && d['new'].length && 'Notification' in window && Notification.permission === 'granted' &&
                document.visibilityState !== 'visible') {
              d['new'].forEach(function (m) {
                var n = new Notification(m.from || 'Mesaj nou', { body: m.subject, tag: 'mp-' + m.uid, icon: '/static/icons.svg' });
                n.onclick = function () { window.focus(); location.href = m.url; };
              });
            }
          } else if (list && d.sig) {
            list.setAttribute('data-sig', d.sig);
          }
        })
        .catch(function (e) { if (e !== 'auth') fails++; })
        .then(function () { busy = false; if (fails < 20) schedule(); });
    };
    document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') { clearTimeout(timer); poll(); } });
    schedule();
  }
})();
