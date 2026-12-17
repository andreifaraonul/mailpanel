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

  // ---- auto refresh of the message list ----
  if (bulk && !location.search.match(/[?&]q=/)) {
    var tick = function () {
      if (!$$('input[name=uid]:checked').length && document.visibilityState === 'visible') location.reload();
      else setTimeout(tick, 60000);
    };
    setTimeout(tick, 60000);
  }
})();
