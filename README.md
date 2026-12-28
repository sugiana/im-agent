# Instant Messaging Agent

Web service berbasis [Pyramid](https://trypyramid.com) dan **JSON-RPC 2.0** (`jsonrpcserver`) untuk mengirim pesan teks melalui command line (WhatsApp, Telegram, dan channel lain yang dikonfigurasi di file `.ini`).

## Fitur

- Endpoint tunggal `POST /send` berformat **JSON-RPC 2.0**.
- Channel dinamis lewat konfigurasi `channel.<nama>` di `.ini` (misal `channel.wa`, `channel.telegram`).
- Background reader berkala lewat konfigurasi `channel.read_<nama>` (misal `channel.read_wa`, `channel.read_telegram`) yang otomatis berbagi lock dengan channel pengirimnya.
- Eksekusi **sinkron** dan aman (`shell=False`, substitusi `{to}` dan `{message}` per argumen).
- **Lock per channel** menggunakan `fcntl.flock` sehingga pengiriman pada channel yang sama selalu antre satu per satu tanpa menghambat channel lain.
- Status keberhasilan berdasarkan **exit code** proses (`0` = `result`, selain `0` / timeout / error OS = JSON-RPC `error` object).


## Chrome di Docker

Web browser Google [Chrome](https://www.google.com/intl/id_id/chrome/) bisa
dikendalikan oleh aplikasi lain. Tujuan di aplikasi ini untuk mengirim dan
menerima pesan WhatsApp. Kita akan pasang di dalam Docker untuk memudahkan
otomasi saat reboot. 

Pasang Docker:

```bash
sudo apt install docker.io docker-compose-v2 docker-buildx
```

Unduh:

1. [Pembuat image](Dockerfile)
2. [Script boot](entrypoint.sh)
3. [Pembuat container](docker-compose.yml)

Buat direktori `profile` yang akan digunakan Chrome:

```bash
mkdir profile
sudo chown 1000:1000 profile
```

User ID 1000 itu sesuai dengan user `ubuntu` yang ada di Docker nanti.

Buat image-nya:

```bash
docker build -t chrome .
```

Buat container:

```bash
docker compose -f docker-compose.yml up -d
```

Untuk mengaksesnya kita gunakan VNC client bernama
[Remmina](https://remmina.org/remmina-vnc/). Pasang di host:

```bash
sudo apt install remmina
```

Jalankan `remmina`:

1. Klik icon +
2. Nama: `Docker Chrome`
3. Protokol: `Pengaya VNC Remmina`
4. Server:  `localhost:5900`
5. Klik Simpan dan sambungkan

Setelah Chrome tampil:

1. Di Chrome buka `https://web.whatsapp.com`
2. Scan QR code dari aplikasi WhatsApp di HP.

Agar Chrome mengingat tab terakhir saat reboot maka:

1. Ke menu Settings > On startup
2. Pilih Continue where you left off

Reboot host untuk memastikan Docker mengaktifkan Chrome.


## AI Agent Pi

File `*.mjs` yang disertakan di sini dibuat oleh [Pi](https://pi.dev). Karena
sudah jadi sebenarnya kita tidak membutuhkannya lagi. Namun *installer*-nya
akan memasang [Node.js](https://nodejs.org) yang dibutuhkan untuk menjalankan
`*.mjs` itu.

Jadi tidak ada salahnya kita pasang Node.js melaluinya:

```bash
curl -fsSL https://pi.dev/install.sh | sh
```


## Pemasangan 

Buat Python virtual environment:

```bash
python3 -m venv ~/env
```

Pasang aplikasi ini:

```bash
~/env/bin/pip install -e .
```

Buat direktori untuk menyimpan pesan:

```bash
mkdir ~/read-wa
```

Salin file konfigurasi:

```
cp development.ini devel.ini
```

Sesuaikan baris `channel.read_wa` dan `reply.wa_dir` pada bagian direktori
penyimpanan pesan yang tadi dibuat.

Jalankan:

```bash
~/env/bin/pserve devel.ini --reload
```

Coba kirim pesan:

```bash
~/env/bin/python client.py http://localhost:6543/send wa 6281122334455 "Halo, apa kabar ?"
```

Untuk unduh pesan otomatis dilakukan oleh aplikasi ini setiap 10 detik sesuai
pengaturan di `reader.interval`. Ia akan menyimpannya di direktori `read-wa`
yang tadi dibuat.


## Membalas Pesan

Untuk memahami isi pesan kita gunakan AI yang menggunakan protokol OpenAI.
Kalau ChatGPT berbayar maka kita bisa gunakan yang gratis seperti
[Alibaba Cloud](https://alibabacloud.com). Daftar dan buatlah API key.

Simpan tautan OpenAI compatible dan API key di file konfigurasi baris
`openai.url` dan `openai.api_key`. Untuk baris `openai.model` sesuaikan dengan
daftar model yang diberikan provider, misalnya `qwen4-max`.

Lalu jalankan daemon-nya:

```bash
~/env/bin/python reply_wa.py devel.ini
```

Dari HP lain cobalah kirim WA ke nomor aplikasi ini:

- Sekarang tanggal berapa ?
- Jumat besok tanggal berapa ?
- 100 hari sejak 17 Agustus 2026 tanggal berapa ?
- Weton hari ini
- Kapan Jumat Legi berikutnya ?


## Lebih Lanjut dengan Pi

Bisa saja script `*.mjs` itu gagal karena perubahan HTML pada web WhatsApp.
Untuk membuatnya lagi kita gunakan Pi tadi.


Jalankan `pi`. Bila tidak dikenali maka logout dan login lagi. Dengan
menjalakannya kali pertama maka terbentuk direktori `~/.pi`. Untuk keluar dari
pi tekan Ctrl D.

Buatlah file `~/.pi/agent/models.json`:

```json
{
  "providers": {
    "alibaba-sg": {
      "baseUrl": "https://ws-....aliyuncs.com/compatible-mode/v1",
      "api": "openai-completions",
      "apiKey": "sk-ws-...",
      "models": [
        {
          "id": "qwen4-max"
        }
      ]
    }
  }
}
```

Agar default maka di file `~/.pi/agent/settings.json` ubah menjadi::

```json
{
  "defaultProvider": "alibaba-sg",
  "defaultModel": "qwen4-max",
  ...
  ...
}
```

Jalankan `pi`, coba perintah berikut:

```
Buat hello.py yang menampilkan "Hello world"
```

Nanti dia akan membuat file itu. Untuk mengulang permintaan sebelumnya tekan
tombol panah atas.

Uji coba selesai, keluar dari `pi`. Pasang ekstensi yang dibutuhkan untuk
mengakses Chrome:

```bash
pi install https://github.com/asofyan/pi-browser-execute
```

Jalankan `pi`, beri perintah:

```bash
Di Chrome tab WhatsApp carilah nomor 6281122334455. Bila nomor belum terdaftar maka kirim pesan ke diri sendiri (Anda) berisi: "6281122334455". Lalu di kotak pesan klik nomor itu agar tampil popup menu. Klik Chat, kirim pesan: "OTP 936085"
```

Berikut hasilnya:

```bash
Selesai. Ringkasan langkah di tab WhatsApp Web:

1. Cari nomor 6281122334455 — tidak terdaftar sebagai kontak/chat (hanya muncul di dalam pesan lama).
2. Kirim ke diri sendiri — dibuka chat +62 812-3456-7890 (Anda), dikirim pesan 6281122334455 (11.59).
3. Klik nomor di pesan — muncul popup menu: Chat dengan +62 811-2233-4455, Tambah ke kontak, Salin nomor telepon.
4. Klik "Chat" — terbuka chat dengan +62 811-22233-4455.
5. Kirim pesan OTP 936085 — terkirim pukul 11.59, status "Dikirim" ✓.
```

Lanjutkan perintah:

```
Simpan caramu itu di file send-wa.mjs
```

Berikut perintah untuk membaca WhatsApp:

```
Di Chrome tab WhatsApp klik menu `Belum dibaca`. Klik setiap pesan dan simpan dalam file JSON termasuk pengirim dan waktunya. Nama file berupa nomor urut.
```

Setelah berhasil lanjutkan::

```
Simpan caramu itu di file read-wa.mjs
```


## Telegram

Di file konfigurasi sesuaikan `channel.telegram_token`. Lalu di
`channel.telegram` sesuaikan nama file konfigurasinya.

Untuk membalas pesan jalankan:

```bash
~/env/bin/python reply_telegram.py devel.ini
```

## SystemD

Agar otomatis aktif saat boot pastikan user mendapat izin:

```bash
sudo loginctl enable-linger sugiana
```

Lalu buat direktori `systemd`:

```bash
mkdir -p ~/.config/systemd/user
```

Karena web service `pserve` tadi menjalankan perintah `node` untuk mengakses
Chrome maka cari tahu ada di direktori mana:

```bash
which node
```

Hasilnya:

```bash
/home/sugiana/.nvm/versions/node/v26.1.0/bin/node
```

Buat file `~/config/systemd/user/im-agent.service`:

```ini
[Service]
WorkingDirectory=/home/sugiana/im-agent
Environment=PATH=/home/sugiana/.nvm/versions/node/v26.1.0/bin
ExecStart=/home/sugiana/env/bin/pserve /home/sugiana/im-agent/devel.ini --reload

[Install]
WantedBy=default.target
```

Matikan `pserve` sebelumnya, lalu aktifkan melalui `systemd` ini:

```bash
systemctl --user enable --now im-agent
```

Untuk melihat log:

```bash
journalctl --user -u im-agent -f
```

Sedangkan untuk `reply-wa.service` tidak perlu `Environment`:

```ini
[Service]
WorkingDirectory=/home/sugiana/im-agent
ExecStart=/home/sugiana/env/bin/python reply_wa.py devel.ini

[Install]
WantedBy=default.target
```

Untuk Telegram karena kerap berakhir *timeout* maka tambahkan *auto restart* dengan jeda 5 detik:

```ini
[Service]
WorkingDirectory=/home/sugiana/im-agent
ExecStart=/home/sugiana/env/bin/python reply_telegram.py devel.ini
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

## Pengingat Terjadwal

Pengguna dapat membuat, melihat, mengubah, dan menghapus pengingat langsung
melalui chat WhatsApp atau Telegram. Jadwal disimpan di database menggunakan
[SQLAlchemy](https://www.sqlalchemy.org/) agar mudah berpindah antara SQLite,
PostgreSQL, atau database lainnya.

Contoh pesan dari pengguna:

- Ingatkan saya besok jam 8 pagi rapat koordinasi
- Ingatkan saya setiap hari kerja jam 09:00 cek laporan
- Ingatkan saya selalu sehari sebelum Jumat Legi
- Jadwal saya apa saja?
- Hapus jadwal ID 1

Bila menggunakan database lain maka sesuaikan file konfigurasi di bagian
`sqlalchemy.url`. Lalu buat tabelnya:

```bash
~/env/bin/python init_db.py devel.ini
```

Riwayat percakapan AI pada `reply_wa.py` dan `reply_telegram.py` juga disimpan
di tabel `chat_messages` sehingga tetap terjaga saat daemon di-restart. Agar
hemat token, hanya pesan terbaru sesuai `reply.history_hours` (default 24 jam)
dan `reply.history_max_messages` (default 20 pesan) yang dikirim ke AI; pesan
yang lebih lama tetap tersimpan di database sebagai arsip.

Jadwalkan di `crontab -e` agar berjalan tiap menit:

```cron
* * * * * cd /home/sugiana/im-agent && /home/sugiana/env/bin/python run_reminders.py devel.ini >> /tmp/reminders.log 2>&1
```

Bila pengiriman gagal maka eksekusi cron menit berikutnya akan mencoba lagi
selama masih dalam batas 60 menit. Ini diatur di file konfigurasi bagian
`scheduler.misfire_grace_minutes`. Bila melewati batas tersebut, jadwal
ditandai `missed` dan dilompati ke jadwal berikutnya, atau dinonaktifkan untuk
pengingat sekali jalan.


