#!/usr/bin/env node
/**
 * send-wa.mjs — Kirim pesan WhatsApp Web ke nama kontak/chat atau nomor HP
 * (termasuk nomor yang belum terdaftar sebagai kontak).
 *
 * Alur (meniru cara manual via browser_execute / CDP):
 *   1. Klik menu filter "Semua" agar pencarian mencakup seluruh chat.
 *   2. Cari penerima (nama atau nomor HP) di kotak pencarian WhatsApp Web.
 *   3. Bila ditemukan di bagian "Chat"/"Kontak"/"Grup" -> buka chat itu langsung.
 *   4. Bila tidak ditemukan:
 *      - Jika penerima bukan nomor HP -> hentikan dengan error (jangan kirim ke "(Anda)").
 *      - Jika penerima adalah nomor HP (hanya angka/+/-):
 *        a. Buka chat diri sendiri "(Anda)", kirim pesan berisi nomor tsb.
 *        b. Klik nomor di dalam pesan yang terkirim -> muncul popup menu.
 *        c. Klik "Chat dengan +62 ..." (data-testid="mi-message-on-whatsapp").
 *   5. Kirim pesan di chat penerima, verifikasi status.
 *
 * Pakai:
 *   node send-wa.mjs <penerima> <pesan>
 *   node send-wa.mjs "Nur Muhammad Husein" "Halo"
 *   node send-wa.mjs "Nur Muhammad Husein" $'Baris 1\n\nBaris 2'
 *   node send-wa.mjs 6285715729753 "OTP 936085"
 *   node send-wa.mjs 6285715729753 "OTP 936085" --ws ws://127.0.0.1:9333/devtools/browser/cdp-share
 *   node send-wa.mjs "Nur Muhammad Husein" "Halo" --dry-run   (cek koneksi & status penerima, tanpa kirim)
 *
 * Syarat:
 *   - Node >= 22 (WebSocket global bawaan).
 *   - Chrome terbuka dengan remote debugging aktif dan tab https://web.whatsapp.com/ sudah login.
 *   - URL CDP default: env BU_CDP_WS / BU_CDP_URL, atau ws://127.0.0.1:9333/devtools/browser/cdp-share.
 */

// ---------- CLI ----------
const argv = process.argv.slice(2)
const opts = { port: null, wsUrl: null, dryRun: false }
const pos = []
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === '--port') opts.port = Number(argv[++i])
  else if (argv[i] === '--ws') opts.wsUrl = argv[++i]
  else if (argv[i] === '--dry-run') opts.dryRun = true
  else pos.push(argv[i])
}
const [rawTarget, pesan] = pos
if (!rawTarget || !pesan) {
  console.error('Pakai: node send-wa.mjs <penerima> <pesan> [--port N | --ws URL] [--dry-run]')
  console.error('Contoh: node send-wa.mjs "Nur Muhammad Husein" "Halo"')
  console.error('Contoh: node send-wa.mjs 6285715729753 "OTP 936085"')
  process.exit(1)
}
const penerima = String(rawTarget).trim()
const isPhoneNumber = /^[+\d][\d\s\-()]*$/.test(penerima) && penerima.replace(/\D/g, '').length >= 6
const digits = isPhoneNumber ? penerima.replace(/\D/g, '') : ''
const searchQuery = isPhoneNumber ? digits : penerima

// ---------- CDP client minimal ----------
class CDP {
  constructor(ws) {
    this.ws = ws
    this.nextId = 1
    this.pending = new Map()
    this.sessionId = null
    ws.addEventListener('message', (e) => {
      let m
      try { m = JSON.parse(String(e.data)) } catch { return }
      if (typeof m.id === 'number') {
        const p = this.pending.get(m.id)
        if (!p) return
        this.pending.delete(m.id)
        m.error ? p.reject(new Error(`${m.error.message} (${m.error.code})`)) : p.resolve(m.result)
      }
    })
  }
  static async connect(wsUrl, timeoutMs = 8000) {
    const ws = new WebSocket(wsUrl)
    await new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error(`Timeout koneksi ke ${wsUrl}`)), timeoutMs)
      ws.addEventListener('open', () => { clearTimeout(t); res() })
      ws.addEventListener('error', () => { clearTimeout(t); rej(new Error(`Gagal koneksi ke ${wsUrl} (403/port tertutup?)`)) })
    })
    return new CDP(ws)
  }
  send(method, params = {}) {
    const id = this.nextId++
    const msg = { id, method, params }
    // Target.* adalah method level browser; sisanya routed ke tab aktif.
    if (this.sessionId && !method.startsWith('Target.')) msg.sessionId = this.sessionId
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject })
      this.ws.send(JSON.stringify(msg))
    })
  }
  async attach(targetId) {
    const r = await this.send('Target.attachToTarget', { targetId, flatten: true })
    this.sessionId = r.sessionId
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
    if (r.exceptionDetails) throw new Error('JS error: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails.text))
    return r.result.value
  }
  async click(x, y) {
    await this.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 })
    await this.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 })
  }
  async enter() {
    const k = { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 }
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', ...k })
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', ...k })
  }
  close() { try { this.ws.close() } catch {} }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

/** Poll sampai ekspresi JS menghasilkan nilai truthy. */
async function waitFor(cdp, expression, timeoutMs = 10000, intervalMs = 400) {
  const deadline = Date.now() + timeoutMs
  let last
  while (Date.now() < deadline) {
    last = await cdp.eval(expression)
    if (last) return last
    await sleep(intervalMs)
  }
  throw new Error(`Timeout menunggu: ${expression.slice(0, 100)} (hasil terakhir: ${JSON.stringify(last)})`)
}

async function connectCDP() {
  if (opts.wsUrl) return CDP.connect(opts.wsUrl)
  const wsUrl = process.env.BU_CDP_WS || process.env.BU_CDP_URL
  if (wsUrl) {
    return CDP.connect(wsUrl)
  }
  const port = opts.port || `9222`
  const r = await fetch(`http://127.0.0.1:${port}/json/version`)
  const j = await r.json()
  return CDP.connect(j.webSocketDebuggerUrl)
}

// ---------- Helper DOM WhatsApp ----------
const SEL = {
  search: `#side input[role="textbox"]`,
  msgBox: `div[contenteditable="true"][data-tab="10"]`,
  pane: `#pane-side`,
  mainHeader: `#main header`,
  msg: `#main [data-testid="msg-container"]`,
  chatMenu: `[data-testid="mi-message-on-whatsapp"]`,
}

/** Klik tombol filter "Semua" (All) agar pencarian tidak terbatas pada tab filter lain. */
async function clickAllFilter(cdp) {
  const btn = await cdp.eval(`(() => {
    const b = document.querySelector('#all-filter') || [...document.querySelectorAll('button')].find(
      (el) => /^(semua|all)$/i.test((el.innerText || '').trim())
    );
    if (!b) return null;
    const r = b.getBoundingClientRect();
    return {
      pressed: b.getAttribute('aria-pressed'),
      cx: Math.round(r.x + r.width / 2),
      cy: Math.round(r.y + r.height / 2),
      text: (b.innerText || '').trim(),
    };
  })()`)
  if (!btn) return null
  if (btn.pressed !== 'true') {
    await cdp.click(btn.cx, btn.cy)
    await sleep(800)
  }
  return btn
}

/** Isi kotak pencarian (native setter + event input agar React sadar). */
async function setSearch(cdp, text) {
  await cdp.eval(`(() => {
    const input = document.querySelector('${SEL.search}');
    if (!input) throw new Error('Kotak pencarian tidak ditemukan');
    input.focus();
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(input, ${JSON.stringify(text)});
    input.dispatchEvent(new Event('input', { bubbles: true }));
    return input.value;
  })()`)
  await sleep(2000) // debounce pencarian WhatsApp
}

/** Klik elemen berdasarkan selector (klik tengah bounding box via CDP mouse). */
async function clickSelector(cdp, selector, index = 0) {
  const rect = await cdp.eval(`(() => {
    const els = document.querySelectorAll(${JSON.stringify(selector)});
    const el = els[${index}];
    if (!el) return null;
    el.scrollIntoView({ block: 'center' });
    const b = el.getBoundingClientRect();
    return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
  })()`)
  if (!rect) throw new Error(`Elemen tidak ditemukan: ${selector}[${index}]`)
  await cdp.click(rect.x, rect.y)
}

/** Tempel teks ke kotak pesan (via paste event agar newline di Lexical terjaga) lalu Enter. */
async function sendMessage(cdp, text) {
  const normalized = String(text).replace(/\r\n?/g, '\n')
  await cdp.eval(`(() => {
    const box = document.querySelector('${SEL.msgBox}');
    if (!box) throw new Error('Kotak pesan tidak ditemukan');
    box.focus();
    const dt = new DataTransfer();
    dt.setData('text/plain', ${JSON.stringify(normalized)});
    box.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
  })()`)
  await sleep(250)
  await cdp.eval(`(() => {
    const box = document.querySelector('${SEL.msgBox}');
    if (box && !box.textContent.trim() && ${JSON.stringify(normalized.trim())}) {
      box.focus();
      document.execCommand('insertText', false, ${JSON.stringify(normalized)});
    }
  })()`)
  await cdp.enter()
  await sleep(1500)
}

const headerText = (cdp) => cdp.eval(`(() => {
  const h = document.querySelector('${SEL.mainHeader}');
  return h ? h.innerText : '';
})()`)

const lastMsg = (cdp) => cdp.eval(`(() => {
  const msgs = document.querySelectorAll('${SEL.msg}');
  const last = msgs[msgs.length - 1];
  return last ? last.innerText.replace(/\\n/g, ' | ') : '';
})()`)

// ---------- Alur utama ----------
async function main() {
  const cdp = await connectCDP()
  try {
    // 1. Cari tab WhatsApp Web
    const { targetInfos } = await cdp.send('Target.getTargets', {})
    const wa = targetInfos.find((t) => t.type === 'page' && t.url.includes('web.whatsapp.com'))
    if (!wa) throw new Error('Tab web.whatsapp.com tidak ditemukan. Buka dan login dulu.')
    await cdp.attach(wa.targetId)
    console.log(`Terhubung ke tab: ${wa.title}`)

    // 2. Pastikan menu filter "Semua" aktif sebelum mencari penerima
    const allBtn = await clickAllFilter(cdp)
    if (allBtn) console.log(`Filter aktif: ${allBtn.text}`)

    // 3. Cari penerima (nama atau nomor HP), tentukan ditemukan atau tidak
    await setSearch(cdp, searchQuery)
    const info = await cdp.eval(`((query, isPhone) => {
      const pane = document.querySelector('${SEL.pane}');
      if (!pane) return { headers: [], matchedRect: null, matchedTitle: null, text: '' };
      const headingEls = [...pane.querySelectorAll('h2, [role="heading"]')];
      const headers = headingEls.map(h => h.innerText.trim());
      const hasValidHeader = headers.some(
        (h) => /kontak|contact|chat|obrolan|grup|group/i.test(h) && !/tidak ditemukan|not found|no results/i.test(h)
      );
      const msgHeading = headingEls.find((h) => /^(pesan|messages)$/i.test(h.innerText.trim())) || null;
      const cells = [...pane.querySelectorAll('[data-testid="cell-frame-container"]')].filter((cell) => {
        if (!hasValidHeader) return false;
        // Abaikan hasil di bawah bagian "Pesan"/"Messages" (bukan daftar chat/kontak)
        if (msgHeading && (msgHeading.compareDocumentPosition(cell) & Node.DOCUMENT_POSITION_FOLLOWING)) {
          return false;
        }
        return true;
      });
      const qLower = query.toLowerCase();
      const qDigits = query.replace(/\\D/g, '');

      // Cari baris hasil yang judulnya cocok (prioritas: persis, lalu memuat query)
      let best = null;
      let bestScore = 0;
      for (const cell of cells) {
        const titleEl = cell.querySelector('span[title]');
        const title = (titleEl?.getAttribute('title') || cell.innerText.split('\\n')[0] || '').trim();
        const tLower = title.toLowerCase();
        const tDigits = title.replace(/\\D/g, '');
        let score = 0;
        if (isPhone && qDigits && tDigits === qDigits) score = 4;
        else if (tLower === qLower) score = 4;
        else if (isPhone && qDigits && tDigits.includes(qDigits)) score = 3;
        else if (tLower.includes(qLower)) score = 3;
        if (score > bestScore) {
          bestScore = score;
          best = { cell, title };
        }
      }

      if (!best && cells.length > 0) {
        const first = cells[0];
        const title = (first.querySelector('span[title]')?.getAttribute('title') || first.innerText.split('\\n')[0] || '').trim();
        best = { cell: first, title };
      }

      let matchedRect = null;
      if (best) {
        best.cell.scrollIntoView({ block: 'center' });
        const b = best.cell.getBoundingClientRect();
        if (b.width > 0 && b.height > 0) {
          matchedRect = { x: b.x + b.width / 2, y: b.y + b.height / 2 };
        }
      }

      return {
        headers,
        hasValidHeader,
        matchedTitle: best?.title || null,
        matchedRect,
        text: pane.innerText.slice(0, 400),
      };
    })(${JSON.stringify(searchQuery)}, ${JSON.stringify(isPhoneNumber)})`)

    const registered = Boolean(info.matchedRect)
    console.log(
      `Hasil pencarian "${searchQuery}" (${isPhoneNumber ? 'nomor HP' : 'nama'}): ` +
      `bagian [${info.headers.join(', ') || 'kosong'}] -> ` +
      `${registered ? `DITEMUKAN (${info.matchedTitle})` : 'TIDAK DITEMUKAN'}`
    )

    if (opts.dryRun) {
      if (registered) {
        console.log(`[dry-run] Pesan "${pesan}" akan dikirim ke "${info.matchedTitle}" (chat ditemukan). Tidak ada pesan dikirim.`)
      } else if (isPhoneNumber) {
        console.log(`[dry-run] Pesan "${pesan}" akan dikirim ke ${penerima} via chat diri sendiri (Anda) -> klik nomor -> popup -> Chat. Tidak ada pesan dikirim.`)
      } else {
        console.log(`[dry-run] Penerima "${penerima}" tidak ditemukan dan bukan nomor HP — prosedur chat diri sendiri (Anda) TIDAK akan dijalankan.`)
      }
      return
    }

    if (registered) {
      // 3a. Penerima ditemukan: klik chat yang cocok, langsung kirim pesan.
      await cdp.click(info.matchedRect.x, info.matchedRect.y)
      await sleep(2000)
    } else if (!isPhoneNumber) {
      // 3b. Bukan nomor HP dan tidak ditemukan: jangan kirim ke "(Anda)".
      throw new Error(`Penerima "${penerima}" tidak ditemukan di WhatsApp Web (bukan nomor HP, prosedur kirim ke "(Anda)" dilewati).`)
    } else {
      // 3c. Nomor HP belum terdaftar: kirim nomor ke chat diri sendiri "(Anda)".
      await setSearch(cdp, 'Anda')
      const selfRect = await cdp.eval(`(() => {
        const pane = document.querySelector('${SEL.pane}');
        const span = [...pane.querySelectorAll('span[dir="auto"]')].find(s => s.textContent.includes('(Anda)'));
        if (!span) return null;
        const item = span.closest('[data-testid="cell-frame-container"]') || span.closest('[role="gridcell"]') || span;
        item.scrollIntoView({ block: 'center' });
        const b = item.getBoundingClientRect();
        return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
      })()`)
      if (!selfRect) throw new Error('Chat diri sendiri "(Anda)" tidak ditemukan di hasil pencarian.')
      await cdp.click(selfRect.x, selfRect.y)
      await waitFor(cdp, `(() => {
        const h = document.querySelector('${SEL.mainHeader}');
        return h && /\\(Anda\\)|Kirim pesan ke diri sendiri|Message yourself/.test(h.innerText);
      })()`)
      console.log('Chat diri sendiri (Anda) terbuka.')

      await sendMessage(cdp, digits)
      await waitFor(cdp, `(() => {
        const msgs = document.querySelectorAll('${SEL.msg}');
        const last = msgs[msgs.length - 1];
        return last && last.innerText.includes(${JSON.stringify(digits)});
      })()`)
      console.log(`Pesan "${digits}" terkirim ke diri sendiri.`)

      // 4. Klik nomor di dalam pesan -> popup menu.
      const linkRect = await waitFor(cdp, `(() => {
        const msgs = document.querySelectorAll('${SEL.msg}');
        const last = msgs[msgs.length - 1];
        if (!last) return null;
        const a = [...last.querySelectorAll('a')].find(a => a.textContent.replace(/\\D/g, '') === ${JSON.stringify(digits)});
        if (!a) return null;
        const b = a.getBoundingClientRect();
        return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
      })()`)
      await cdp.click(linkRect.x, linkRect.y)
      await waitFor(cdp, `!!document.querySelector('${SEL.chatMenu}')`)
      console.log('Popup menu muncul.')

      // 5. Klik "Chat dengan +62 ..." -> buka chat nomor tsb.
      await clickSelector(cdp, SEL.chatMenu)
      await waitFor(cdp, `(() => {
        const h = document.querySelector('${SEL.mainHeader}');
        return h && h.innerText.replace(/\\D/g, '').includes(${JSON.stringify(digits)});
      })()`)
      console.log(`Chat dengan ${penerima} terbuka.`)
    }

    // 6. Kirim pesan utama.
    const prevLastId = await cdp.eval(`(() => {
      const msgs = document.querySelectorAll('${SEL.msg}');
      const last = msgs[msgs.length - 1];
      return last?.closest('[data-id]')?.getAttribute('data-id') || null;
    })()`)
    const firstLine = pesan.replace(/\r\n?/g, '\n').split('\n').map((s) => s.trim()).find(Boolean) || pesan
    await sendMessage(cdp, pesan)
    const sent = await waitFor(cdp, `(() => {
      const msgs = document.querySelectorAll('${SEL.msg}');
      const last = msgs[msgs.length - 1];
      if (!last) return null;
      const id = last.closest('[data-id]')?.getAttribute('data-id') || null;
      const isNew = id ? id !== ${JSON.stringify(prevLastId)} : last.innerText.includes(${JSON.stringify(firstLine)});
      return isNew ? last.innerText.replace(/\\n/g, ' | ') : null;
    })()`)
    const status = await cdp.eval(`(() => {
      const msgs = document.querySelectorAll('${SEL.msg}');
      const last = msgs[msgs.length - 1];
      const el = [...last.querySelectorAll('[aria-label]')].map(e => e.getAttribute('aria-label')).filter(l => /Dikirim|Terkirim|Dibaca|Sent|Delivered|Read/.test(l));
      return el[el.length - 1] || 'status tidak diketahui';
    })()`)
    console.log(`Pesan terkirim: "${sent}" — status: ${status.trim()}`)
    console.log('SELESAI.')
  } finally {
    cdp.close()
  }
}

main().catch((e) => { console.error('GAGAL:', e.message); process.exit(1) })
