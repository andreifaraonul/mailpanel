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

  // ---- show / hide password ----
  $$('[data-pwshow]').forEach(function (b) {
    var box = b.parentNode, inp = box.querySelector('input');
    var set = function (show) {
      inp.type = show ? 'text' : 'password';
      box.classList.toggle('shown', show);
      b.title = show ? 'Ascunde parola' : 'Arată parola';
      b.setAttribute('aria-label', b.title);
    };
    b.addEventListener('click', function () { set(inp.type === 'password'); inp.focus(); });
    set(false);
  });

  // ---- profile pictures: fall back to initials when there is no picture ----
  document.addEventListener('error', function (e) {
    var t = e.target;
    if (t && t.tagName === 'IMG' && t.parentNode && t.parentNode.classList && t.parentNode.classList.contains('avatar')) t.remove();
  }, true);
  $$('.avatar img').forEach(function (im) { if (im.complete && im.naturalWidth === 0) im.remove(); });

  // ---- choose a profile picture: crop to a square and shrink in the browser, then upload ----
  $$('[data-avatar-pick]').forEach(function (inp) {
    inp.addEventListener('change', function () {
      var file = inp.files && inp.files[0]; if (!file) return;
      if (!/^image\//.test(file.type)) { alert('Alege o imagine (JPG, PNG).'); return; }
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        var S = 320, c = document.createElement('canvas'); c.width = S; c.height = S;
        var x = c.getContext('2d'), side = Math.min(img.naturalWidth, img.naturalHeight);
        x.fillStyle = '#fff'; x.fillRect(0, 0, S, S);
        x.imageSmoothingQuality = 'high';
        x.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, S, S);
        URL.revokeObjectURL(url);
        var form = inp.closest('form');
        form.querySelector('[data-avatar-value]').value = c.toDataURL('image/jpeg', 0.88);
        form.submit();
      };
      img.onerror = function () { URL.revokeObjectURL(url); alert('Imaginea nu a putut fi citită.'); };
      img.src = url;
    });
  });

  // ---- quota picker: 'Nelimitat' hides the number ----
  $$('[data-quota]').forEach(function (box) {
    var inp = box.querySelector('input'), sel = box.querySelector('select');
    var sync = function () {
      var unl = sel.value === 'unlimited';
      inp.hidden = unl; inp.disabled = unl;
      if (!unl && !inp.value) inp.value = sel.value === 'MB' ? 2048 : (sel.value === 'GB' ? 5 : 1);
    };
    sel.addEventListener('change', function () { sync(); if (!inp.hidden) inp.focus(); });
    sync();
  });

  // ---- auto-reply sender name: live preview ----
  $$('[data-ar-name]').forEach(function (inp) {
    var pv = inp.closest('label').querySelector('[data-ar-preview] b');
    var sync = function () { if (pv) pv.textContent = inp.value.trim() || inp.getAttribute('data-default') || inp.closest('label').querySelector('.ar-sender .muted').textContent.replace(/[<>]/g, ''); };
    inp.addEventListener('input', sync);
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

  // ---- message body: fits its content, follows the dark theme ----
  var isDark = function () { return document.documentElement.getAttribute('data-theme') === 'dark'; };
  var lum = function (c) {
    var m = /rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?/.exec(c || ''); if (!m) return null;
    if (m[4] !== undefined && parseFloat(m[4]) < 0.15) return null;
    var f = function (v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(+m[1]) + 0.7152 * f(+m[2]) + 0.0722 * f(+m[3]);
  };
  var darkenDoc = function (d) {
    // only for "simple" HTML mails: lift dark text, drop light backgrounds; designed newsletters keep their look
    var w = d.defaultView;
    Array.prototype.forEach.call(d.body.querySelectorAll('*'), function (el) {
      if (/^(IMG|svg|VIDEO|PICTURE|BR|HR)$/i.test(el.tagName)) return;
      var cs = w.getComputedStyle(el);
      var bl = lum(cs.backgroundColor);
      if (bl !== null && bl > 0.35) el.style.setProperty('background-color', 'transparent', 'important');
      var tl = lum(cs.color);
      if (tl !== null && tl < 0.25) {
        var m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(cs.color);
        var r = +m[1], g = +m[2], b = +m[3], mx = Math.max(r, g, b), mn = Math.min(r, g, b);
        if (mx - mn < 40) el.style.setProperty('color', '#dbe2ee', 'important');           // greys / black
        else {                                                                           // keep hue, lighten
          var k = 0.55;
          el.style.setProperty('color', 'rgb(' + Math.round(r + (255 - r) * k) + ',' + Math.round(g + (255 - g) * k) + ',' + Math.round(b + (255 - b) * k) + ')', 'important');
        }
      }
      if (lum(cs.borderTopColor) !== null && lum(cs.borderTopColor) > 0.6 && cs.borderTopStyle !== 'none' && parseFloat(cs.borderTopWidth) > 0)
        el.style.setProperty('border-color', '#2a3347', 'important');
    });
  };
  $$('iframe.body-frame').forEach(function (fr) {
    var designed = false, themed = null;
    var fit = function () {
      try {
        var d = fr.contentDocument; if (!d || !d.body) return;
        var b = d.body, cs = d.defaultView.getComputedStyle(b);
        var h = Math.ceil(b.getBoundingClientRect().height + parseFloat(cs.marginTop) + parseFloat(cs.marginBottom));
        // wide content that overflows horizontally adds a scrollbar
        if (d.documentElement.scrollWidth > d.documentElement.clientWidth + 1) h += 18;
        h = Math.min(Math.max(h, 64), 60000);
        if (Math.abs(h - fr.offsetHeight) > 1) fr.style.height = h + 'px';
      } catch (e) { }
    };
    var theme = function () {
      try {
        var d = fr.contentDocument; if (!d || !d.body) return;
        designed = d.body.classList.contains('designed');
        fr.classList.toggle('designed', designed);
        var dark = isDark();
        if (themed === dark) return;
        if (themed === true && !dark) { themed = null; fr.classList.add('pending'); fr.contentWindow.location.reload(); return; }
        d.documentElement.classList.toggle('dark', dark && !designed);
        if (dark && !designed && d.body.classList.contains('simple')) darkenDoc(d);
        themed = dark;
      } catch (e) { }
    };
    fr.addEventListener('load', function () {
      themed = null; theme(); fit(); fr.classList.remove('pending');
      try {
        var d = fr.contentDocument;
        if (window.ResizeObserver) new ResizeObserver(fit).observe(d.body);
        Array.prototype.forEach.call(d.images, function (im) { im.addEventListener('load', fit); });
        d.addEventListener('toggle', fit, true);
      } catch (e) { }
      var n = 0, t = setInterval(function () { fit(); if (++n > 16) clearInterval(t); }, 250);
    });
    if (fr.contentDocument && fr.contentDocument.readyState === 'complete' && fr.contentDocument.body && fr.contentDocument.body.childNodes.length) {
      theme(); fit(); fr.classList.remove('pending');
    }
    new MutationObserver(function () { theme(); fit(); }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    window.addEventListener('resize', fit);
  });

  // ---- rich text editor (compose, Gmail-like) ----
  $$('[data-rte]').forEach(function (box) {
    var form = box.closest('form');
    var area = box.querySelector('.rte-area');
    var text = form.querySelector('[data-rte-text]');
    var fmt = form.querySelector('[data-rte-format]');
    var hidden = form.querySelector('[data-rte-html]');
    var toggle = box.querySelector('[data-rte-toggle]');
    var saved = null;
    var exec = function (cmd, val) {
      area.focus();
      if (saved) { var s = getSelection(); s.removeAllRanges(); s.addRange(saved); saved = null; }
      try { document.execCommand('styleWithCSS', false, cmd === 'hiliteColor' || cmd === 'foreColor'); } catch (e) { }
      document.execCommand(cmd, false, val === undefined ? null : val);
      sync(); state();
    };
    var keepSel = function () {
      var s = getSelection();
      if (s.rangeCount && area.contains(s.anchorNode)) saved = s.getRangeAt(0).cloneRange();
    };
    var blank = function () {
      var t = area.textContent.replace(/​/g, '').trim();
      return !t && !area.querySelector('img,hr,li,blockquote');
    };
    var sync = function () { area.classList.toggle('blank', blank() && area.innerHTML !== '' && !area.querySelector('.mp-signature,.gmail_quote')); };
    var state = function () {
      $$('button[data-cmd]', box).forEach(function (b) {
        var c = b.getAttribute('data-cmd');
        if (/^(bold|italic|underline|strikeThrough|insertUnorderedList|insertOrderedList|justifyCenter|justifyRight)$/.test(c)) {
          var on = false; try { on = document.queryCommandState(c); } catch (e) { }
          b.classList.toggle('on', on);
        }
      });
    };
    var insertImage = function (file) {
      if (!file || !/^image\/(png|jpe?g|gif|webp)$/.test(file.type)) return;
      if (file.size > 3 * 1024 * 1024) { alert('Imaginea e prea mare (max 3 MB). Atașeaz-o ca fișier.'); return; }
      var r = new FileReader();
      r.onload = function () { exec('insertHTML', '<img src="' + r.result + '" alt="' + (file.name || 'imagine').replace(/["<>&]/g, '') + '">'); };
      r.readAsDataURL(file);
    };
    var link = function () {
      keepSel();
      var cur = '';
      var s = getSelection(); var n = s.anchorNode; while (n && n !== area) { if (n.nodeName === 'A') { cur = n.getAttribute('href'); break; } n = n.parentNode; }
      var url = prompt('Adresa linkului (https://… sau mailto:…)', cur || 'https://');
      if (url === null) { saved = null; return; }
      url = url.trim();
      if (!url || url === 'https://') { exec('unlink'); return; }
      if (!/^(https?:|mailto:|#)/i.test(url)) url = (/@/.test(url) && !/\//.test(url) ? 'mailto:' : 'https://') + url;
      var sel = saved && !saved.collapsed;
      if (sel) exec('createLink', url);
      else exec('insertHTML', '<a href="' + url.replace(/"/g, '&quot;') + '">' + url.replace(/^mailto:/i, '').replace(/[<>&]/g, '') + '</a>&nbsp;');
    };

    $$('button[data-cmd]', box).forEach(function (b) {
      b.addEventListener('mousedown', function (e) { e.preventDefault(); });
      b.addEventListener('click', function () {
        var c = b.getAttribute('data-cmd');
        if (c === 'link') return link();
        if (c === 'quote') {
          var inQ = false; try { inQ = /blockquote/i.test(document.queryCommandValue('formatBlock')); } catch (e) { }
          return exec('formatBlock', inQ ? '<div>' : '<blockquote>');
        }
        if (c === 'removeFormat') { exec('removeFormat'); exec('unlink'); return; }
        exec(c);
      });
    });
    $$('select[data-cmd]', box).forEach(function (sel) {
      sel.addEventListener('mousedown', keepSel);
      sel.addEventListener('focus', keepSel);
      sel.addEventListener('change', function () { exec(sel.getAttribute('data-cmd'), sel.value); });
    });
    $$('input[type=color][data-cmd]', box).forEach(function (inp) {
      var sw = inp.parentNode.querySelector('i');
      var apply = function () { if (sw) sw.style.background = inp.value; exec(inp.getAttribute('data-cmd'), inp.value); keepSel(); };
      inp.addEventListener('mousedown', keepSel);
      inp.addEventListener('click', keepSel);
      inp.addEventListener('change', apply);
    });
    $$('input[type=file][data-cmd=image]', box).forEach(function (inp) {
      inp.parentNode.addEventListener('mousedown', keepSel);
      inp.addEventListener('change', function () { Array.prototype.forEach.call(inp.files, insertImage); inp.value = ''; });
    });

    area.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && (e.key === 'k' || e.key === 'K')) { e.preventDefault(); link(); }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); if (form.requestSubmit) form.requestSubmit(); else form.submit(); }
    });
    area.addEventListener('paste', function (e) {
      var dt = e.clipboardData; if (!dt) return;
      var imgs = Array.prototype.filter.call(dt.files || [], function (f) { return /^image\//.test(f.type); });
      if (imgs.length && !dt.getData('text/html')) { e.preventDefault(); imgs.forEach(insertImage); }
    });
    area.addEventListener('drop', function (e) {
      var fs = e.dataTransfer && e.dataTransfer.files;
      if (fs && fs.length && Array.prototype.every.call(fs, function (f) { return /^image\//.test(f.type); })) {
        e.preventDefault();
        var r = document.caretRangeFromPoint ? document.caretRangeFromPoint(e.clientX, e.clientY) : null;
        if (r) { var s = getSelection(); s.removeAllRanges(); s.addRange(r); }
        Array.prototype.forEach.call(fs, insertImage);
      }
    });
    ['input', 'keyup', 'mouseup', 'focus'].forEach(function (ev) { area.addEventListener(ev, function () { sync(); state(); }); });
    document.addEventListener('selectionchange', function () { if (document.activeElement === area) state(); });

    // plain text <-> formatted
    var toHtml = function (t) {
      return t.split('\n').map(function (l) {
        return '<div>' + (l ? l.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') : '<br>') + '</div>';
      }).join('');
    };
    var setMode = function (plain) {
      box.classList.toggle('plain', plain);
      text.classList.toggle('hidden', !plain);
      fmt.value = plain ? 'text' : 'html';
      toggle.querySelector('span').textContent = plain ? 'Text formatat' : 'Text simplu';
      if (plain) { text.value = area.innerText.replace(/\n{3,}/g, '\n\n'); text.focus(); text.setSelectionRange(0, 0); }
      else { area.innerHTML = toHtml(text.value); area.focus(); }
    };
    toggle.addEventListener('click', function () {
      var plain = !box.classList.contains('plain');
      if (plain && area.querySelector('img,b,strong,i,em,u,font,span[style],a,ul,ol,table') &&
          !confirm('Treci la text simplu? Formatarea și imaginile din text se vor pierde.')) return;
      setMode(plain);
    });

    form.addEventListener('submit', function () {
      if (box.classList.contains('plain')) { fmt.value = 'text'; hidden.value = ''; return; }
      fmt.value = 'html';
      hidden.value = blank() ? '' : area.innerHTML;
      text.value = area.innerText;
    });

    sync(); state();
    if (area.hasAttribute('data-autofocus')) {
      area.focus();
      var r = document.createRange(); r.setStart(area, 0); r.collapse(true);
      var s = getSelection(); s.removeAllRanges(); s.addRange(r);
      area.scrollTop = 0; window.scrollTo(0, 0);
    }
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
