#!/usr/bin/env node
/**
 * read-wa.mjs — Klik menu "Belum dibaca" pada tab Chrome WhatsApp Web via CDP,
 * buka setiap obrolan yang belum dibaca, simpan pesan (termasuk pengirim
 * dan waktunya) ke file JSON bernomor urut (1.json, 2.json, ...), lalu klik
 * "Hapus obrolan" pada kontak terkait.
 *
 * Pakai:
 *   node read-wa.mjs
 *   node read-wa.mjs --out ./pesan
 *   node read-wa.mjs --start 1
 *   node read-wa.mjs --dry-run
 *   node read-wa.mjs --ws ws://127.0.0.1:9333/devtools/browser/cdp-share
 *   node read-wa.mjs --port 9333
 *
 * Syarat:
 *   - Node >= 22 (WebSocket global bawaan).
 *   - Chrome terbuka dengan remote debugging aktif dan tab web.whatsapp.com sudah login.
 *   - URL CDP default: env BU_CDP_WS / BU_CDP_URL, atau ws://127.0.0.1:9333/devtools/browser/cdp-share.
 */

import { mkdir, readdir, writeFile } from 'node:fs/promises'
import path from 'node:path'

// ---------- CLI ----------
const argv = process.argv.slice(2)
const opts = { wsUrl: null, port: null, outDir: '.', startNum: null, dryRun: false }
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === '--ws') opts.wsUrl = argv[++i]
  else if (argv[i] === '--port') opts.port = Number(argv[++i])
  else if (argv[i] === '--out') opts.outDir = argv[++i]
  else if (argv[i] === '--start') opts.startNum = Number(argv[++i])
  else if (argv[i] === '--dry-run') opts.dryRun = true
  else if (argv[i] === '-h' || argv[i] === '--help') {
    console.log('Pakai: node read-wa.mjs [--out DIR] [--start N] [--dry-run] [--ws URL | --port N]')
    process.exit(0)
  }
}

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
      ws.addEventListener('error', () => { clearTimeout(t); rej(new Error(`Gagal koneksi ke ${wsUrl}`)) })
    })
    return new CDP(ws)
  }

  send(method, params = {}) {
    const id = this.nextId++
    const msg = { id, method, params }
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
    const r = await this.send('Runtime.evaluate', {
      expression,
      returnByValue: true,
      awaitPromise: true,
    })
    if (r.exceptionDetails) {
      throw new Error('JS error: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails.text))
    }
    return r.result.value
  }

  async click(x, y) {
    await this.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 })
    await this.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 })
  }

  async pressEscape() {
    const k = { key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 }
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', ...k })
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', ...k })
  }

  close() {
    try { this.ws.close() } catch {}
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function connectCDP() {
  if (opts.wsUrl) return CDP.connect(opts.wsUrl)
  const wsUrl = process.env.BU_CDP_WS || process.env.BU_CDP_URL
  if (wsUrl) {
    return CDP.connect(wsUrl)
  }
  const port = opts.port | `9222`
  const r = await fetch(`http://127.0.0.1:${port}/json/version`)
  const j = await r.json()
  return CDP.connect(j.webSocketDebuggerUrl)
}

/** Tentukan nomor urut awal berikutnya berdasarkan file <angka>.json yang sudah ada. */
async function nextFileNumber(dir) {
  if (Number.isInteger(opts.startNum) && opts.startNum > 0) return opts.startNum
  let max = 0
  try {
    const files = await readdir(dir)
    for (const f of files) {
      const m = f.match(/^(\d+)\.json$/)
      if (m) max = Math.max(max, Number(m[1]))
    }
  } catch { /* direktori belum ada */ }
  return max + 1
}

/** Ubah pasangan tanggal (DD/MM/YYYY) & jam (HH.MM atau HH:MM) menjadi "YYYY-MM-DD HH:MM". */
function formatWaktu(dateStr, timeStr) {
  const cleanTime = (timeStr || '').replace('.', ':').trim()
  const dm = (dateStr || '').match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/)
  if (dm) {
    const dd = dm[1].padStart(2, '0')
    const mm = dm[2].padStart(2, '0')
    const yyyy = dm[3]
    return cleanTime ? `${yyyy}-${mm}-${dd} ${cleanTime}` : `${yyyy}-${mm}-${dd}`
  }
  return [dateStr, cleanTime].filter(Boolean).join(' ').trim() || null
}

/** Klik tombol filter "Belum dibaca" di WhatsApp Web. */
async function clickUnreadFilter(cdp) {
  const btn = await cdp.eval(`(() => {
    const b = [...document.querySelectorAll('button')].find(
      (el) => /belum dibaca|unread/i.test(el.innerText || '')
    );
    if (!b) return null;
    const r = b.getBoundingClientRect();
    return {
      pressed: b.getAttribute('aria-pressed'),
      cx: Math.round(r.x + r.width / 2),
      cy: Math.round(r.y + r.height / 2),
      text: (b.innerText || '').replace(/\\s+/g, ' ').trim(),
    };
  })()`)
  if (!btn) throw new Error('Tombol filter "Belum dibaca" tidak ditemukan.')
  if (btn.pressed !== 'true') {
    await cdp.click(btn.cx, btn.cy)
    await sleep(1000)
  }
  return btn
}

/** Ambil daftar chat yang tampak pada #pane-side. */
async function getVisibleChats(cdp) {
  return cdp.eval(`(() => {
    const pane = document.querySelector('#pane-side');
    if (!pane) return [];
    const rows = [...pane.querySelectorAll('[role="row"]')];
    return rows.map((row) => {
      const cell = row.querySelector('[data-testid="cell-frame-container"]') || row;
      const rect = cell.getBoundingClientRect();
      const titleSpans = [...row.querySelectorAll('span[title]')]
        .map((s) => s.getAttribute('title'))
        .filter(Boolean);
      const unreadBadge = [...row.querySelectorAll('span[aria-label]')]
        .map((s) => s.getAttribute('aria-label'))
        .find((l) => /belum dibaca|unread/i.test(l)) || null;
      const countMatch = unreadBadge ? unreadBadge.match(/(\\d+)/) : null;
      const unreadCount = countMatch ? Number(countMatch[1]) : 1;
      const rawText = (row.innerText || '').trim();
      return {
        title: titleSpans[0] || rawText.split('\\n')[0] || '',
        unreadBadge,
        unreadCount,
        cx: Math.round(rect.x + rect.width / 2),
        cy: Math.round(rect.y + rect.height / 2),
        w: Math.round(rect.width),
        h: Math.round(rect.height),
      };
    }).filter((x) => x.w > 0 && x.h > 0 && x.title);
  })()`)
}

/** Ekstrak pesan dari obrolan yang sedang terbuka pada #main. */
async function extractMessages(cdp, chatTitle, unreadCount) {
  const raw = await cdp.eval(`((chatTitle) => {
    const main = document.querySelector('#main');
    if (!main) return { messages: [], unreadDividerIdx: -1 };

    function extractTextWithEmoji(node) {
      if (!node) return '';
      let out = '';
      for (const child of node.childNodes) {
        if (child.nodeType === 3) out += child.nodeValue;
        else if (child.nodeType === 1) {
          if (child.tagName === 'IMG' && child.getAttribute('alt')) out += child.getAttribute('alt');
          else if (child.tagName === 'BR') out += '\\n';
          else out += extractTextWithEmoji(child);
        }
      }
      return out;
    }

    // Cari penanda "N PESAN BELUM DIBACA" bila tersedia di #main
    const unreadMarkerEl = [...main.querySelectorAll('span, div')].find(
      (el) => el.childElementCount === 0 && /^\\d+\\s+(pesan.*belum dibaca|unread message)/i.test((el.textContent || '').trim())
    ) || null;

    const rows = [...main.querySelectorAll('[role="row"]')];
    const messages = [];
    let unreadDividerIdx = -1;

    for (const row of rows) {
      const preEl = row.querySelector('[data-pre-plain-text]');
      const metaEl = row.querySelector('[data-testid="msg-meta"]');
      // Lewati baris non-pesan (mis. banner enkripsi end-to-end)
      if (!preEl && !metaEl) continue;

      if (
        unreadMarkerEl &&
        unreadDividerIdx === -1 &&
        (unreadMarkerEl.compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING)
      ) {
        unreadDividerIdx = messages.length;
      }

      const prePlain = preEl?.getAttribute('data-pre-plain-text') || null;
      let parsedTime = null;
      let parsedDate = null;
      let parsedSender = null;
      if (prePlain) {
        const m = prePlain.match(/^\\[([^,\\]]+),\\s*([^\\]]+)\\]\\s*(.*?):\\s*$/);
        if (m) {
          parsedTime = m[1].trim();
          parsedDate = m[2].trim();
          parsedSender = m[3].trim();
        }
      }

      const metaText = metaEl?.innerText?.trim() || null;
      const ariaLabels = [...row.querySelectorAll('[aria-label]')]
        .map((e) => e.getAttribute('aria-label'))
        .filter(Boolean);
      const senderAria = ariaLabels.find((l) => l.endsWith(':'))?.replace(/:$/, '').trim() || null;
      const isOutgoing = ariaLabels.some((l) => /^Anda:|^You:/i.test(l));

      // Kutipan pesan (reply)
      const quotedEl = row.querySelector('[data-testid="quoted-message"]');
      let quoted = null;
      if (quotedEl) {
        const qLines = extractTextWithEmoji(quotedEl).split('\\n').map((s) => s.trim()).filter(Boolean);
        if (qLines.length >= 2) {
          quoted = { pengirim: qLines[0], isi: qLines.slice(1).join('\\n') };
        } else if (qLines.length === 1) {
          // Kadang nama pengirim & isi kutipan menempel dalam satu baris; cek span anak
          const spans = [...quotedEl.querySelectorAll('span[dir="auto"]')].map((s) => extractTextWithEmoji(s).trim()).filter(Boolean);
          if (spans.length >= 2) {
            quoted = { pengirim: spans[0], isi: spans.slice(1).join(' ') };
          } else {
            quoted = { isi: qLines[0] };
          }
        }
      }

      // Isi teks pesan (top-level .selectable-text.copyable-text di luar kutipan)
      const textEls = [...row.querySelectorAll('.selectable-text.copyable-text')].filter((el) => {
        if (el.closest('[data-testid="quoted-message"]')) return false;
        let p = el.parentElement;
        while (p && p !== row) {
          if (p.classList?.contains('selectable-text') && p.classList?.contains('copyable-text')) return false;
          p = p.parentElement;
        }
        return true;
      });
      let text = textEls.map((el) => extractTextWithEmoji(el).trim()).filter(Boolean).join('\\n') || null;

      // Label media bila tidak ada teks (stiker, gambar tanpa caption, dll.)
      const mediaLabels = ariaLabels.filter(
        (l) => !l.endsWith(':') && !/^(Dikirim|Terkirim|Dibaca|Disampaikan|Sent|Delivered|Read|Pesan yang dikutip|Teruskan media)/i.test(l.trim())
      );
      if (!text && mediaLabels.length) {
        text = '[' + mediaLabels.join(', ') + ']';
      }

      // Fallback pengirim pada grup saat data-pre-plain-text tidak ada (mis. balasan emoji/stiker)
      let fallbackSender = null;
      if (!parsedSender && !isOutgoing) {
        if (senderAria) {
          fallbackSender = senderAria;
        } else {
          const rawLines = (row.innerText || '').split('\\n').map((s) => s.trim()).filter(Boolean);
          if (rawLines.length > 0 && rawLines[0] !== text && rawLines[0] !== metaText && rawLines[0] !== quoted?.pengirim) {
            fallbackSender = rawLines[0];
          } else {
            fallbackSender = chatTitle;
          }
        }
      }

      messages.push({
        isOutgoing,
        sender: parsedSender || (isOutgoing ? 'Anda' : fallbackSender),
        date: parsedDate,
        time: parsedTime || metaText,
        text,
        quoted,
      });
    }

    return { messages, unreadDividerIdx };
  })(${JSON.stringify(chatTitle)})`)

  // Lengkapi tanggal kosong dari pesan sebelumnya atau tanggal hari ini
  const now = new Date()
  const todayStr = `${String(now.getDate()).padStart(2, '0')}/${String(now.getMonth() + 1).padStart(2, '0')}/${now.getFullYear()}`
  let lastDate = todayStr
  for (const m of raw.messages) {
    if (m.date) lastDate = m.date
    else m.date = lastDate
  }

  // Ambil hanya pesan yang belum dibaca (berdasarkan marker unread, atau N pesan terakhir)
  let selected
  if (raw.unreadDividerIdx >= 0) {
    selected = raw.messages.slice(raw.unreadDividerIdx)
  } else {
    selected = raw.messages.slice(-Math.max(1, unreadCount))
  }

  return selected.map((m) => {
    const item = {
      pengirim: m.sender || chatTitle,
      waktu: formatWaktu(m.date, m.time),
      isi: m.text ?? '',
    }
    if (m.quoted) item.kutipan = m.quoted
    return item
  })
}

/** Tunggu sampai elemen menghasilkan koordinat stabil (tidak sedang animasi). */
async function waitStableRect(cdp, expression, timeoutMs = 4000, intervalMs = 150) {
  const deadline = Date.now() + timeoutMs
  let prev = null
  while (Date.now() < deadline) {
    const cur = await cdp.eval(expression)
    if (cur && prev && Math.abs(cur.cx - prev.cx) <= 1 && Math.abs(cur.cy - prev.cy) <= 1) {
      return cur
    }
    prev = cur
    await sleep(intervalMs)
  }
  return prev
}

/** Klik menu "Hapus obrolan" dan konfirmasi pada obrolan yang sedang terbuka di #main. */
async function deleteCurrentChat(cdp, chatTitle) {
  const matchHint = chatTitle.slice(0, 15)
  const headerOk = await cdp.eval(`(() => {
    const h = (document.querySelector('#main header')?.innerText || '').trim();
    return Boolean(h && h.includes(${JSON.stringify(matchHint)}));
  })()`)
  if (!headerOk) {
    return { deleted: false, reason: 'header #main tidak cocok dengan kontak terkait' }
  }

  const menuBtn = await cdp.eval(`(() => {
    const header = document.querySelector('#main header');
    if (!header) return null;
    const b =
      header.querySelector('button[aria-label="Menu"]') ||
      header.querySelector('button[title="Menu"]') ||
      [...header.querySelectorAll('button, [role="button"]')].find((el) =>
        /^menu$/i.test((el.getAttribute('aria-label') || el.getAttribute('title') || '').trim())
      );
    if (!b) return null;
    const r = b.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return null;
    return { cx: Math.round(r.x + r.width / 2), cy: Math.round(r.y + r.height / 2) };
  })()`)
  if (!menuBtn) {
    return { deleted: false, reason: 'tombol Menu di header obrolan tidak ditemukan' }
  }

  await cdp.click(menuBtn.cx, menuBtn.cy)
  await sleep(200)

  // Tunggu dropdown menu selesai animasi dan cari item "Hapus obrolan" / "Delete chat"
  const deleteItem = await waitStableRect(cdp, `(() => {
    const items = [...document.querySelectorAll('[role="menuitem"], [role="button"], li')];
    for (const el of items) {
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      const label = (el.getAttribute('aria-label') || '').trim();
      const text = (el.innerText || '').trim();
      if (/^(hapus obrolan|delete chat)$/i.test(label) || /^(hapus obrolan|delete chat)$/i.test(text)) {
        return { cx: Math.round(r.x + r.width / 2), cy: Math.round(r.y + r.height / 2), text: text || label };
      }
    }
    return null;
  })()`, 3500, 150)

  if (!deleteItem) {
    await cdp.pressEscape()
    await sleep(250)
    return { deleted: false, reason: 'menu "Hapus obrolan" tidak tersedia' }
  }

  await cdp.click(deleteItem.cx, deleteItem.cy)
  await sleep(200)

  // Tunggu dialog konfirmasi selesai animasi lalu klik tombol "Hapus" / "Hapus obrolan"
  const confirmBtn = await waitStableRect(cdp, `(() => {
    const dialogs = [...document.querySelectorAll('[role="dialog"], [data-animate-modal-popup="true"]')];
    for (const d of dialogs) {
      if (!/hapus|delete/i.test(d.innerText || '')) continue;
      const btn = [...d.querySelectorAll('button, [role="button"]')].find((b) => {
        const r = b.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) return false;
        const t = (b.innerText || '').trim();
        return /^(hapus|hapus obrolan|delete|delete chat)$/i.test(t);
      });
      if (btn) {
        const r = btn.getBoundingClientRect();
        return { cx: Math.round(r.x + r.width / 2), cy: Math.round(r.y + r.height / 2), text: (btn.innerText || '').trim() };
      }
    }
    return null;
  })()`, 5000, 150)

  if (!confirmBtn) {
    await cdp.pressEscape()
    await sleep(250)
    return { deleted: false, reason: 'tombol konfirmasi hapus tidak ditemukan' }
  }

  await cdp.click(confirmBtn.cx, confirmBtn.cy)

  // Tunggu dialog konfirmasi tertutup
  const closeDeadline = Date.now() + 5000
  while (Date.now() < closeDeadline) {
    const stillOpen = await cdp.eval(`Boolean(document.querySelector('[role="dialog"], [data-animate-modal-popup="true"]'))`)
    if (!stillOpen) break
    await sleep(150)
  }
  await sleep(500)

  return { deleted: true }
}

// ---------- Main ----------
async function main() {
  const cdp = await connectCDP()
  try {
    const { targetInfos } = await cdp.send('Target.getTargets')
    const tab = targetInfos.find((t) => t.type === 'page' && (t.url || '').includes('web.whatsapp.com'))
    if (!tab) throw new Error('Tab web.whatsapp.com tidak ditemukan di Chrome.')

    await cdp.send('Target.activateTarget', { targetId: tab.targetId })
    await cdp.attach(tab.targetId)

    const filterBtn = await clickUnreadFilter(cdp)
    console.log(`Filter aktif: ${filterBtn.text}`)

    if (opts.dryRun) {
      const chats = (await getVisibleChats(cdp)).filter((c) => c.unreadBadge)
      if (!chats.length) {
        console.log('Tidak ada pesan belum dibaca.')
      } else {
        for (const [i, c] of chats.entries()) {
          console.log(`${i + 1}. ${c.title} (${c.unreadBadge})`)
        }
      }
      return
    }

    await mkdir(opts.outDir, { recursive: true })
    let fileNum = await nextFileNumber(opts.outDir)
    const visited = new Set()
    let savedCount = 0

    for (let round = 0; round < 100; round++) {
      const chats = await getVisibleChats(cdp)
      const next = chats.find((c) => !visited.has(c.title) && c.unreadBadge)
      if (!next) break

      visited.add(next.title)
      await cdp.click(next.cx, next.cy)

      // Tunggu sampai header #main menampilkan obrolan yang diklik
      const matchHint = next.title.slice(0, 15)
      const deadline = Date.now() + 10000
      while (Date.now() < deadline) {
        const h = await cdp.eval(`(document.querySelector('#main header')?.innerText || '').trim()`)
        if (h && h.includes(matchHint)) break
        await sleep(250)
      }
      await sleep(1000)

      const pesan = await extractMessages(cdp, next.title, next.unreadCount)
      const data = {
        chat: next.title,
        jumlah_belum_dibaca: next.unreadCount,
        pesan,
      }

      const filePath = path.join(opts.outDir, `${fileNum}.json`)
      await writeFile(filePath, JSON.stringify(data, null, 2) + '\n', 'utf8')
      console.log(`Tersimpan: ${filePath} — ${next.title} (${pesan.length} pesan)`)
      fileNum++
      savedCount++

      const del = await deleteCurrentChat(cdp, next.title)
      if (del.deleted) {
        console.log(`Obrolan dihapus: ${next.title}`)
      } else {
        console.log(`Obrolan tidak dihapus (${next.title}): ${del.reason}`)
      }
    }

    if (savedCount === 0) {
      console.log('Tidak ada pesan belum dibaca.')
    } else {
      console.log(`Selesai. Total ${savedCount} file JSON disimpan.`)
    }
  } finally {
    cdp.close()
  }
}

main().catch((e) => {
  console.error('GAGAL:', e.message)
  process.exit(1)
})
