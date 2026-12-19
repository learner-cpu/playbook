(function () {
  // ---- availability grid ----
  var wrap = document.querySelector('[data-grid]');
  if (wrap) {
    var form = document.getElementById('holdForm');
    var bar = document.querySelector('[data-bar]');
    var countEl = bar.querySelector('[data-count]');
    var totalEl = bar.querySelector('[data-total]');
    var max = parseInt(wrap.dataset.max, 10) || 8;
    var selected = new Map(); // key -> price

    function cell(key) { return wrap.querySelector('.slot[data-key="' + key + '"]'); }

    function refresh() {
      var total = 0;
      selected.forEach(function (p) { total += p; });
      countEl.textContent = selected.size;
      totalEl.textContent = total % 1 ? total.toFixed(2) : total;
      bar.hidden = selected.size === 0;
    }

    wrap.addEventListener('click', function (e) {
      var btn = e.target.closest('.slot');
      if (!btn) return;
      var key = btn.dataset.key;
      if (btn.dataset.state === 'selected') {
        selected.delete(key);
        btn.dataset.state = 'free';
      } else if (btn.dataset.state === 'free') {
        if (selected.size >= max) { alert('You can hold up to ' + max + ' hours at once.'); return; }
        selected.set(key, parseFloat(btn.dataset.price));
        btn.dataset.state = 'selected';
      }
      refresh();
    });

    bar.querySelector('[data-clear]').addEventListener('click', function () {
      selected.forEach(function (_, key) { var c = cell(key); if (c) c.dataset.state = 'free'; });
      selected.clear();
      refresh();
    });

    form.addEventListener('submit', function () {
      form.querySelectorAll('input[name="slots"]').forEach(function (i) { i.remove(); });
      selected.forEach(function (_, key) {
        var input = document.createElement('input');
        input.type = 'hidden'; input.name = 'slots'; input.value = key;
        form.appendChild(input);
      });
    });

    // Keep the grid fresh while the guest is deciding.
    function poll() {
      fetch(wrap.dataset.api + '?date=' + wrap.dataset.date, { credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          var dropped = false;
          wrap.querySelectorAll('.slot').forEach(function (c) {
            var s = data.states[c.dataset.key];
            if (s) {
              if (c.dataset.state === 'selected') { selected.delete(c.dataset.key); dropped = true; }
              if (c.dataset.state !== 'past') { c.dataset.state = s; c.disabled = s === 'taken' || s === 'mine'; }
            } else if (c.dataset.state === 'taken' || c.dataset.state === 'mine') {
              c.dataset.state = 'free'; c.disabled = false;
            }
          });
          if (dropped) { refresh(); alert('Someone just booked a slot you picked. It has been removed from your selection.'); }
        })
        .catch(function () {});
    }
    setInterval(poll, 20000);
  }

  // ---- hold countdown ----
  var timer = document.querySelector('[data-deadline]');
  if (timer) {
    var deadline = new Date(timer.dataset.deadline).getTime();
    var left = timer.querySelector('[data-left]');
    var tick = function () {
      var s = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      left.textContent = s;
      timer.classList.toggle('low', s <= 30);
      if (s === 0) { clearInterval(iv); location.reload(); }
    };
    var iv = setInterval(tick, 1000);
    tick();
  }
})();
