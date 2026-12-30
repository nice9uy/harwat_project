// When the server is busy (templates/_server_sibuk.html):
// - a request someone clicked for that is still waiting after ANTREAN_MS shows
//   "Server sedang sibuk… dalam antrean" at the top until it is answered;
// - a request that failed (5xx, 429, timeout, no connection) opens a dialog
//   that says why (pesanGagal) and whose "Coba lagi" sends the same request
//   again. One the server refused (other 4xx) says so too, without "Coba
//   lagi": the same request would be refused again. htmx leaves the page as it
//   was on an error, so whatever was typed or picked (photos too) is still
//   there and nothing has to be filled in again.
// So that a full-page form (Pemeriksaan, Perbaikan, Ganti Password, the
// confirm dialogs...) gets the same, the POST forms in <main> are sent through
// htmx too (boosted): a failed one no longer leaves the page for an error page.
(function () {
  const ANTREAN_MS = 2500;
  let menunggu = 0;
  let timer = null;
  let ulangi = null;

  const el = (id) => document.getElementById(id);

  // The dialog's title and text for each way a request can fail: a 500 is a
  // bug (stored in Log Error), not a busy server.
  const PESAN = {
    error: ['Terjadi kesalahan di server',
      'Permintaan Anda gagal diproses karena ada kesalahan di server. Kesalahan ini sudah dicatat; bila terus berulang, laporkan ke admin.'],
    mati: ['Server sedang tidak tersedia',
      'Server sedang dimulai ulang atau dalam pemeliharaan. Tunggu sebentar lalu coba lagi.'],
    lambat: ['Server terlalu lama menjawab',
      'Kemungkinan karena banyak pengguna yang mengirim bersamaan. Tunggu sebentar lalu coba lagi.'],
    sibuk: ['Server sedang sibuk',
      'Terlalu banyak permintaan dalam waktu singkat. Tunggu sebentar lalu coba lagi.'],
    putus: ['Koneksi terputus',
      'Tidak bisa terhubung ke server. Periksa koneksi internet Anda lalu coba lagi.'],
    ditolak: ['Permintaan ditolak',
      'Belum ada yang disimpan. Halaman ini mungkin sudah kedaluwarsa (misalnya karena Anda masuk lagi di tab lain), atau Anda tidak lagi memiliki akses. Muat ulang halaman ini, lalu ulangi.'],
    hilang: ['Data tidak ditemukan',
      'Data ini mungkin sudah dihapus pengguna lain. Muat ulang halaman untuk melihat yang terbaru.'],
    besar: ['Kiriman terlalu besar',
      'Belum ada yang disimpan. Kurangi jumlah atau ukuran foto, lalu simpan lagi.'],
    salah: ['Permintaan tidak bisa diproses',
      'Belum ada yang disimpan. Muat ulang halaman ini, lalu ulangi.'],
  };

  // kode: the HTTP status, or 'timeout' / 'putus' when no answer came.
  function pesanGagal(kode) {
    let jenis = 'error';
    if (kode === 'putus') jenis = 'putus';
    else if (kode === 'timeout' || kode === 504) jenis = 'lambat';
    else if (kode === 429) jenis = 'sibuk';
    else if (kode === 502 || kode === 503) jenis = 'mati';
    else if (kode === 403) jenis = 'ditolak';
    else if (kode === 404) jenis = 'hilang';
    else if (kode === 413) jenis = 'besar';
    else if (kode >= 400 && kode < 500) jenis = 'salah';
    const [judul, isi] = PESAN[jenis];
    const keterangan = kode === 'putus' ? 'Tanpa koneksi' : kode === 'timeout' ? 'Waktu tunggu habis' : `Kode ${kode}`;
    const bisaUlang = !['ditolak', 'hilang', 'besar', 'salah'].includes(jenis);
    return { judul, isi, keterangan, bisaUlang };
  }
  window.pesanGagal = pesanGagal;

  function antrean(tampil) {
    const t = el('antrean-sibuk');
    if (t) t.hidden = !tampil;
  }

  function diklik(detail) {
    const pemicu = detail.requestConfig && detail.requestConfig.triggeringEvent;
    return pemicu && (pemicu.type === 'click' || pemicu.type === 'submit');
  }

  function caraUlang(detail) {
    const elt = detail.elt;
    const pemicu = detail.requestConfig && detail.requestConfig.triggeringEvent;
    if (elt.tagName === 'FORM') {
      const pengirim = pemicu && pemicu.submitter;
      return () => (pengirim && elt.contains(pengirim) ? elt.requestSubmit(pengirim) : elt.requestSubmit());
    }
    return () => htmx.trigger(elt, (pemicu && pemicu.type) || 'click');
  }

  function bukaDialog(pesan, fn) {
    const m = el('server-sibuk');
    if (!m) return;
    ulangi = fn;
    m.querySelector('[data-sibuk-judul]').textContent = pesan.judul;
    m.querySelector('[data-sibuk-isi]').textContent = pesan.isi;
    m.querySelector('[data-sibuk-detail]').textContent = pesan.keterangan;
    m.querySelector('[data-sibuk-ulang]').hidden = !pesan.bisaUlang;
    m.querySelector('[data-sibuk-tetap]').hidden = !pesan.bisaUlang;
    m.hidden = false;
    m.querySelector(pesan.bisaUlang ? '[data-sibuk-ulang]' : '[data-sibuk-tutup]').focus();
  }

  function tutupDialog() {
    const m = el('server-sibuk');
    if (m) m.hidden = true;
    ulangi = null;
  }

  // Counted off when the request itself ends (its xhr's loadend), not on
  // htmx:afterRequest: that one is fired on the element that sent it, which
  // the answer may have replaced by then (a form re-rendered with its
  // errors), and from a detached element it never reaches document.
  document.addEventListener('htmx:beforeRequest', (e) => {
    if (!diklik(e.detail) || !e.detail.xhr) return;
    if (++menunggu === 1) timer = setTimeout(() => antrean(true), ANTREAN_MS);
    e.detail.xhr.addEventListener('loadend', () => {
      if (--menunggu <= 0) {
        menunggu = 0;
        clearTimeout(timer);
        antrean(false);
      }
    }, { once: true });
  });

  function gagal(e, kode) {
    if (!diklik(e.detail)) return;
    bukaDialog(pesanGagal(kode), caraUlang(e.detail));
  }
  document.addEventListener('htmx:responseError', (e) => {
    gagal(e, e.detail.xhr.status);
  });
  document.addEventListener('htmx:sendError', (e) => gagal(e, 'putus'));
  document.addEventListener('htmx:timeout', (e) => gagal(e, 'timeout'));

  document.addEventListener('click', (e) => {
    if (e.target.closest('[data-sibuk-ulang]')) {
      const fn = ulangi;
      tutupDialog();
      if (fn) fn();
    } else if (e.target.closest('[data-sibuk-tutup]') || e.target.id === 'server-sibuk') {
      tutupDialog();
    }
  });
  document.addEventListener('keydown', (e) => {
    const m = el('server-sibuk');
    if (e.key === 'Escape' && m && !m.hidden) {
      e.stopImmediatePropagation();
      tutupDialog();
    }
  }, true);

  // The full-page POST forms of <main>, boosted (see above). Not: forms htmx
  // already sends, ones opening elsewhere (target) or marked data-tanpa-ajax.
  function boost(root) {
    const main = document.querySelector('main');
    if (!main || !window.htmx) return;
    const forms = root.matches && root.matches('form') ? [root] : root.querySelectorAll('form');
    for (const form of forms) {
      if (!main.contains(form) || (form.getAttribute('method') || '').toLowerCase() !== 'post') continue;
      if (form.hasAttribute('hx-post') || form.hasAttribute('hx-boost') || form.target || form.hasAttribute('data-tanpa-ajax')) continue;
      form.setAttribute('hx-boost', 'true');
      htmx.process(form);
    }
  }
  document.addEventListener('htmx:load', (e) => boost(e.detail.elt));
  document.addEventListener('DOMContentLoaded', () => boost(document));
})();
