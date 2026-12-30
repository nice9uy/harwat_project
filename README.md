# Harwat

Aplikasi Pemeliharaan dan Perawatan Kendaraan dan Non Kendaraan: pendataan kendaraan,
pemeriksaan, perbaikan, kendaraan rusak/tidak layak pakai, laporan, dan dashboard per matra.

Dibangun dengan Django + django-bolt, HTMX, Alpine.js, dan Tailwind CSS. Seluruh layanan
(aplikasi, PostgreSQL + PgBouncer, Valkey, Garage, WireGuard, nginx) berjalan di Podman.

## Menjalankan

Cukup satu perintah. Dijalankan dari folder proyek, di Linux:

```bash
./dev.sh    # pengembangan: kode langsung dari folder ini, muat ulang otomatis, DEBUG aktif
./prod.sh   # produksi: image dibangun, 3 replika aplikasi di belakang nginx
```

| | `./dev.sh` | `./prod.sh` |
|---|---|---|
| Alamat | http://localhost:8001 | http://localhost:8000 dan https://localhost:8443 |
| Database | SQLite (`db.sqlite3`) | PostgreSQL (1 primary + 2 replica) |
| Foto | folder `media/` | bucket Garage |
| Pengaturan | `.env.dev` (disalin dari `.env.dev.example`) | `.env.prod` (dibuat otomatis) |
| Berjalan di | terminal (Ctrl+C untuk berhenti) | latar belakang |

Yang dikerjakan kedua skrip secara otomatis, sehingga tidak perlu disiapkan dulu:

1. **Memasang komponen yang belum ada** (`scripts/pasang-komponen.sh`): podman,
   podman-compose, curl, dan untuk produksi juga openssl dan envsubst — beserta paket
   pendamping podman tanpa root dan rentang sub-id pengguna. Pengelola paket yang dikenali:
   apt, dnf, yum, zypper, pacman, apk. Pemasangan memakai `sudo`, jadi bisa meminta password.
   Mesin yang sudah lengkap tidak diubah apa pun.
2. **Membangun CSS** (`scripts/build-css.sh`) bila `static/dist/output.css` belum ada.
   Binary Tailwind diunduh sendiri ke `bin/` dan dicek SHA-256-nya terhadap nilai yang
   tercatat di skrip; binary yang tidak cocok tidak dipakai. Versi lain
   (`TAILWIND_VERSION`) butuh `TAILWIND_SHA256` dari `sha256sums.txt` rilis itu.
3. **Mematikan kontainer yang sedang berjalan**, lalu menjalankannya ulang. Hanya kontainer
   aplikasi ini yang disentuh; kontainer proyek lain dan semua volume (data) dibiarkan.
4. **Menjalankan migrasi database.**

Untuk melihat apa yang akan dipasang tanpa memasangnya:

```bash
PASANG_SIMULASI=1 bash -c 'source scripts/pasang-komponen.sh; pasang_komponen podman podman-compose curl openssl envsubst'
```

### Catatan pengembangan (`./dev.sh`)

- Dev dan produksi memakai nama kontainer yang sama, jadi **tidak bisa berjalan bersamaan**:
  menjalankan yang satu mematikan yang lain.
- Agar bisa dibuka dari HP di jaringan yang sama, pakai alamat IP yang dicetak skrip.
- Untuk tunnel HTTPS (localtonet, ngrok), isi dulu alamatnya:
  `DJANGO_CSRF_TRUSTED_ORIGINS=https://alamat-tunnel ./dev.sh`
- Menu **Server** menampilkan daftar kontainer lewat `podman.socket`; skrip mencoba
  mengaktifkannya (`systemctl --user enable --now podman.socket`).
- Setelah mengubah template atau kelas Tailwind, bangun ulang CSS: `./scripts/build-css.sh`

### Catatan produksi (`./prod.sh`)

- Pada jalan pertama skrip membuat `.env.prod` berisi semua rahasia (kunci Django, password
  database, kunci Garage, kunci WireGuard). **Cadangkan berkas ini**; ia tidak masuk git.
  Jalan berikutnya hanya menambah pengaturan yang belum ada dan tidak pernah menimpa isinya.
- Isi sendiri di `.env.prod`:
  - `DJANGO_ALLOWED_HOSTS` — tambahkan nama domain atau IP publik bila ada. Nama mesin dan semua
    IP-nya ditambahkan sendiri setiap `./prod.sh` dijalankan, jadi bila IP server berganti
    (DHCP), cukup jalankan `./prod.sh` lagi; tanpa itu alamat baru dijawab `Bad Request (400)`.
  - `VPN_SERVER_ENDPOINT=<ip-publik>:51820` — tanpa ini config VPN anggota tidak bisa dipakai.
  - `BATAS_LOGIN_IP` (bawaan 30) — gagal login per alamat dalam 15 menit sebelum alamat itu
    dikunci 15 menit. Naikkan (mis. `200`) bila router mengganti alamat asal antar-subnet (SNAT),
    karena semua pengguna di belakangnya lalu tampak sebagai satu alamat.
- Setelah kontainer hidup, skrip menjalankan migrasi, menulis config server WireGuard, mengisi
  daftar satuan (Kodam, Korem, Kodim, Koramil) bila masih kosong, dan menghitung ulang status kendaraan.
- Di akhir, skrip mencetak kontainer yang berjalan dan status replikasi database
  (seharusnya 2 baris `streaming`).

### Memasang ulang versi baru (`./redeploy.sh`)

Satu perintah untuk memperbarui produksi: mencadangkan database, memperbarui kode, menjalankan
`./prod.sh`, lalu memeriksa bahwa aplikasi menjawab. Data (database, foto, backup, kunci VPN)
tidak hilang; hanya kontainernya yang diganti.

```bash
# Di server:
./redeploy.sh                # git pull dari GitHub, lalu pasang ulang
./redeploy.sh --tanpa-pull   # pasang ulang kode yang sudah ada

# Dari mesin pengembangan (mengirim commit di mesin ini langsung ke server lewat SSH,
# jadi bisa dipakai walau belum di-push ke GitHub):
./redeploy.sh nice9uy@10.10.157.147
./redeploy.sh nice9uy@10.10.157.147 /home/nice9uy/Documents/harwat_project
```

Yang dikirim dari mesin pengembangan hanya yang sudah di-commit. Password SSH diminta sekali.
Skrip berhenti dengan pesan bila server punya commit yang tidak ada di mesin ini, atau bila
aplikasi tidak menjawab setelah dipasang.

## Daftar perintah produksi

Semua perintah dijalankan di server, dari folder proyek (mis. `~/harwat_project`). Nama
kontainer berawalan `podman_` (`podman_app1_1`, `podman_nginx_1`, `podman_postgres_1`, dan
seterusnya). Perintah `manage.py` dijalankan di `podman_app1_1`; ketiga replika aplikasi
memakai database yang sama, jadi cukup di satu kontainer.

### Pemasangan pertama di server baru

```bash
git clone https://github.com/nice9uy/harwat_project.git
cd harwat_project
./prod.sh                                   # memasang komponen, membuat .env.prod, menjalankan semuanya
nano .env.prod                              # isi VPN_SERVER_ENDPOINT (dan domain di DJANGO_ALLOWED_HOSTS)
./prod.sh                                   # jalankan ulang agar pengaturan itu terpakai
podman exec -it podman_app1_1 python manage.py createsuperuser
```

Database baru selalu kosong: **belum ada satu pengguna pun**, jadi superuser pertama harus
dibuat dengan `createsuperuser` (username, email boleh kosong, password dua kali). Setelah itu
buka `https://<alamat-server>:8443/login/`. Akun Admin, Pimpinan, dan tim dibuat dari dalam
aplikasi oleh superuser.

Setelah server reboot, aplikasi menyala sendiri: `./prod.sh` memasang user service
`harwat.service` yang menjalankan semua kontainer proyek saat server menyala. Syaratnya
pengguna server "linger" (prod.sh mencoba mengaktifkannya; bila gagal, sekali saja):

```bash
sudo loginctl enable-linger "$(id -un)"
```

Memeriksa:

```bash
systemctl --user status harwat.service           # active (exited) = kontainer sudah dinyalakan
journalctl --user -u harwat.service -n 30        # log menyalakan kontainer saat boot
loginctl show-user "$(id -un)" -p Linger         # harus Linger=yes
```

Bila firewall `ufw` aktif, buka port aplikasi dan VPN:

```bash
sudo ufw allow 8000/tcp     # HTTP
sudo ufw allow 8443/tcp     # HTTPS
sudo ufw allow 51820/udp    # WireGuard (VPN_PORT)
sudo ufw status
```

### Memperbarui dan menjalankan ulang

```bash
./redeploy.sh                 # backup database, git pull, ./prod.sh, cek aplikasi menjawab
./redeploy.sh --tanpa-pull    # sama, tanpa git pull
git pull && ./prod.sh         # cara manual (tanpa backup otomatis sebelum memasang)
```

Mematikan seluruh aplikasi (data di volume tetap ada; hidupkan lagi dengan `./prod.sh`):

```bash
podman-compose --env-file .env.prod -f podman/compose.yml -f podman/compose.prod.yml down
```

Jangan menambah `-v` pada `down`: itu menghapus volume, termasuk database, foto, dan backup.

Menjalankan ulang satu kontainer saja:

```bash
podman restart podman_nginx_1
podman restart podman_app1_1 podman_app2_1 podman_app3_1
```

### Memeriksa keadaan

```bash
podman ps -a --format '{{.Names}}\t{{.Status}}'      # semua kontainer dan statusnya
podman logs -f --tail 100 podman_app1_1                # log aplikasi (Ctrl+C untuk keluar)
podman logs --tail 50 podman_nginx_1                   # log nginx
podman stats --no-stream                               # pemakaian CPU dan memori
ss -ltn | grep -E ':(8000|8443)'                       # nginx mendengarkan di port aplikasi?
curl -sk -o /dev/null -w '%{http_code}\n' https://127.0.0.1:8443/   # 302 = aplikasi menjawab
```

Galat aplikasi juga tercatat di menu **Log Error** (khusus superuser).

Bila nginx berstatus `Created` dan port 8000/8443 tidak terbuka, `prod.sh` berhenti sebelum
selesai. Jalankan `./prod.sh` lagi dan perhatikan pesan galatnya.

### Pengguna

```bash
podman exec -it podman_app1_1 python manage.py createsuperuser             # superuser baru
podman exec -it podman_app1_1 python manage.py changepassword <username>   # ganti password
podman exec podman_app1_1 python manage.py buka_blokir_ip 203.0.113.7      # buka blokir satu IP/CIDR
podman exec podman_app1_1 python manage.py buka_blokir_ip --semua          # buka semua blokir IP
podman exec podman_app1_1 python manage.py samakan_satuan_tim              # tampilkan anggota yang satuan atau matranya beda dari Ketua Tim
podman exec podman_app1_1 python manage.py samakan_satuan_tim --terapkan   # samakan sungguhan
```

### Database

```bash
podman exec podman_app1_1 python manage.py migrate --noinput         # migrasi (prod.sh menjalankannya)
podman exec podman_app1_1 python manage.py showmigrations --plan     # [ ] = migrasi yang belum jalan
podman exec -it podman_postgres_1 psql -U bmn_harwat -d bmn_harwat   # konsol SQL (\q untuk keluar)
podman exec podman_postgres_1 psql -U bmn_harwat -d bmn_harwat -c "select client_addr, state from pg_stat_replication"
```

### Backup

Backup dibuat dan dipulihkan dari menu **Backup** (khusus superuser). Tab **Backup Otomatis**
mengatur jadwal dan salinan ke Nextcloud/WebDAV atau S3; kontainer `podman_penjadwal_1`
menjalankannya. Dari terminal:

```bash
podman exec podman_app1_1 python manage.py shell -c "from accounts import backup; print(backup.buat('database').name)"   # database saja
podman exec podman_app1_1 python manage.py shell -c "from accounts import backup; print(backup.buat('lengkap').name)"    # database + foto
podman exec podman_app1_1 python manage.py backup_otomatis           # jalankan backup otomatis bila sudah waktunya
podman exec podman_app1_1 ls -lh /app/backup                         # daftar backup
podman cp podman_app1_1:/app/backup/<nama-berkas> ~/                  # salin satu backup ke luar kontainer
podman logs --tail 50 podman_penjadwal_1                             # log penjadwal backup otomatis
```

Unggah lewat menu Backup dibatasi 200 MB. Batas itu ada di dua tempat yang harus diubah
bersama: `MAX_UPLOAD_MB` di `.env.prod` dan `client_max_body_size` di `podman/nginx.conf`.
Backup yang lebih besar disalin langsung ke server; namanya harus berpola `backup-<tanggal>-<jam>-lengkap.zip`:

```bash
podman cp backup-20260101-080000-lengkap.zip podman_app1_1:/app/backup/
podman exec -u 0 podman_app1_1 chown app:app /app/backup/backup-20260101-080000-lengkap.zip
```

Selama pemulihan pengguna lain melihat halaman pemeliharaan. Backup mencatat versi aplikasinya:
backup dari versi yang lebih baru, atau dari sebelum susunan data berubah, ditolak dengan
keterangan. Backup dari versi yang lebih baru cukup menunggu aplikasi diperbarui. Backup lama
yang ditolak dipulihkan lewat **server lain yang databasenya kosong**:

1. Di server lain itu, pasang versi aplikasi saat backup dibuat (`git checkout <commit>`, lalu
   `./prod.sh`) dan pulihkan backup lama tersebut.
2. Perbarui aplikasinya di sana (`git checkout master`, lalu `./prod.sh`). Data lama ikut
   disesuaikan pada langkah ini.
3. Buat backup baru di sana, lalu pulihkan backup baru itu di server utama.

Jangan memasang versi lama di server utama: databasenya sudah mencatat semua penyesuaian data
sebagai selesai, sehingga data lama yang dipulihkan tidak akan disesuaikan, tanpa pesan apa pun.

Cadangkan juga `.env.prod` dan folder `podman/tls/`: keduanya tidak ada di backup aplikasi
maupun di git. `.env.prod` menyimpan kunci Django (yang juga mengenkripsi sandi Nextcloud/S3
Backup Otomatis), password database, kunci Garage, dan kunci WireGuard.

### Data dan perawatan lain

```bash
podman exec podman_app1_1 python manage.py impor_satuan              # isi daftar Kodam/Korem/Kodim/Koramil (aman diulang, tetapi satuan yang sudah diganti nama atau dihapus akan muncul lagi)
podman exec podman_app1_1 python manage.py hitung_status_kendaraan   # hitung ulang status Siap/Rusak Ringan/Rusak Berat
podman exec podman_app1_1 python manage.py vpn_server_conf           # tulis ulang wg0.conf dari peer di database
podman exec podman_app1_1 python manage.py impor_media /app/migrasi-media   # salin foto lama ke Garage
podman exec podman_app1_1 python manage.py impor_sqlite              # salin SQLite lama ke PostgreSQL (hanya database kosong)
./scripts/perbarui-tls.sh                                            # perbarui sertifikat HTTPS sekarang
./scripts/build-css.sh                                               # bangun ulang CSS (Tailwind)
```

### Pengembangan (`./dev.sh`)

Kontainer dev bernama `podman_app_1`:

```bash
podman exec -it podman_app_1 python manage.py createsuperuser
podman exec podman_app_1 python manage.py migrate
podman logs -f podman_app_1
```

## HTTPS (mkcert)

Produksi melayani HTTP di port 8000 dan HTTPS di port 8443. Sertifikatnya dibuat otomatis oleh
`./prod.sh` (`scripts/siapkan-tls.sh`) dengan mkcert, untuk `localhost`, nama mesin, dan semua
alamat IP mesin itu. mkcert diunduh sendiri ke `bin/` bila belum terpasang. Sertifikat dibuat
ulang hanya bila alamat mesin berubah atau masa berlakunya hampir habis.

Sertifikat ini ditandatangani otoritas lokal, bukan otoritas publik, jadi browser akan memberi
peringatan sampai otoritas itu diimpor **di tiap perangkat yang membuka aplikasi**:

1. Unduh `http://<alamat-server>:8000/rootCA.pem`.
2. Impor sebagai otoritas tepercaya:
   - Chrome/Edge: Settings → Privacy and security → Security → Manage certificates →
     Authorities → Import, centang "Trust this certificate for identifying websites".
   - Firefox: Settings → Privacy & Security → Certificates → View Certificates → Authorities → Import.
   - Android: Settings → Security → Encryption & credentials → Install a certificate → CA certificate.
   - Windows: klik dua kali berkasnya → Install Certificate → Trusted Root Certification Authorities.
3. Buka `https://<alamat-server>:8443`.

Nama atau alamat tambahan (mis. domain atau IP publik): tambahkan `TLS_NAMA=harwat.lan,203.0.113.7` (dipisah koma) di `.env.prod`.
Folder `podman/tls/` berisi kunci sertifikat dan kunci otoritas; ia tidak masuk git dan jangan dibagikan.

### Tanpa nomor port (https://alamat-server)

Secara bawaan nginx dibuka di port 8000 (HTTP) dan 8443 (HTTPS). Agar alamatnya cukup
`https://alamat-server` tanpa `:8443`, isi di `.env.prod`:

```
PORT_HTTP=80
PORT_HTTPS=443
```

Podman tanpa root tidak boleh membuka port di bawah 1024, jadi sekali saja di server itu izinkan:

```bash
echo 'net.ipv4.ip_unprivileged_port_start=80' | sudo tee /etc/sysctl.d/99-harwat-port.conf && sudo sysctl --system
```

Lalu jalankan `./prod.sh` (atau `./redeploy.sh`). `prod.sh` berhenti dengan pesan ini bila izinnya belum ada.

### Diakses dari internet (IP publik)

IP publik biasanya dipegang firewall/router kantor, bukan server. Di firewall itu, admin
jaringan meneruskan (port forwarding / "Virtual IP") IP publik ke IP server, **hanya** port
`443/tcp`, `80/tcp`, dan `51820/udp` (VPN). Port 22 (SSH) jangan diteruskan.

Lalu di `.env.prod` server (ganti `203.0.113.7` dengan IP publiknya):

```
DJANGO_ALLOWED_HOSTS=...,203.0.113.7   # tambahkan di akhir; tanpa ini: Bad Request (400)
TLS_NAMA=203.0.113.7                   # sertifikat HTTPS juga untuk IP publik
VPN_SERVER_ENDPOINT=203.0.113.7:51820  # config VPN anggota memakai IP publik
DJANGO_HTTPS_SAJA=True                 # wajib bila terbuka ke internet
```

dan jalankan `./prod.sh`. Dengan `DJANGO_HTTPS_SAJA=True` cookie sesi hanya lewat HTTPS dan
nginx mengalihkan setiap request HTTP ke HTTPS, kecuali `/rootCA.pem` (perangkat perlu
mengunduhnya dulu). Sertifikat mkcert tetap memberi peringatan di perangkat yang belum
mengimpor `rootCA.pem`; untuk akses publik yang rapi pakai nama domain dengan sertifikat
publik (mis. Let's Encrypt). Mematikannya: `DJANGO_HTTPS_SAJA=False` lalu `./prod.sh`.

## Data produksi

- **Database** — PostgreSQL 17. `postgres` adalah primary; aplikasi membaca dan menulis lewat
  `pgbouncer`. `postgres-replica1` dan `postgres-replica2` adalah salinan baca-saja yang
  mengikuti primary (streaming replication). Aplikasi tidak membaca dari replica. Cek:

  ```bash
  podman exec podman_postgres_1 psql -U bmn_harwat -d bmn_harwat -c "select client_addr, state from pg_stat_replication"
  ```

  **Failover manual**: bila primary hilang, naikkan satu replica
  (`podman exec podman_postgres-replica1_1 gosu postgres pg_ctl promote -D /var/lib/postgresql/data`)
  lalu arahkan `DB_HOST` milik `pgbouncer` ke replica itu. Tidak ada yang melakukannya otomatis.
- **Foto** — disimpan di bucket Garage (`harwat_main/storage.py`) dan disajikan lewat
  `/media/...` hanya untuk pengguna yang sudah login.
- **Backup** — dibuat dari menu Backup (khusus superuser), tersimpan di volume backup
  (`/app/backup` di kontainer aplikasi). Tab Backup Otomatis membuatnya terjadwal dan bisa
  mengirim salinan ke Nextcloud/WebDAV atau S3.
- **Pindahan dari susunan lama** — jalan pertama `./prod.sh` menyalin foto dari kontainer lama
  ke `migrasi/media/`, lalu `manage.py impor_sqlite` (SQLite lama → PostgreSQL, hanya ke
  database kosong) dan `manage.py impor_media` (foto → Garage). Aman diulang.
- **nginx** membagi beban ke tiga replika aplikasi (`app1`, `app2`, `app3`) dan menyajikan
  `/static/` langsung dari volume bersama.
- **tepi** membuka port publik (`PORT_HTTP`/`PORT_HTTPS`) di jaringan host dan meneruskan
  setiap koneksi ke nginx beserta IP asli pengunjung (PROXY protocol). Tanpa ini Podman tanpa
  root membuat semua pengunjung tampak dari satu alamat, sehingga batas login per IP dan
  Hacking Activity tidak bisa membedakan pengunjung. Cek: kolom pertama `podman logs
  podman_nginx_1` harus berisi IP pengunjung, bukan `10.89.0.x`.

## VPN (WireGuard)

Anggota tim tersambung lewat WireGuard. Config tiap anggota (QR code, teks untuk disalin, dan
berkas unduhan) ada di kolom VPN pada menu Anggota Tim. Jaringan `VPN_SUBNET` (bawaan
`10.13.0.0/19`) cukup untuk 8.189 anggota, jadi 4.096 pengguna tertampung. Akun yang dinonaktifkan tidak bisa login
walaupun VPN-nya masih tersambung.

## Peran pengguna

| Peran | Yang bisa dilakukan |
|---|---|
| Superuser | Semua menu, termasuk Kendaraan, Non Kendaraan, Form Group, Server, Backup, Admin Panel |
| Admin | Mengelola pengguna dan satuan, laporan, dashboard matranya sendiri, mencatat servis |
| Pimpinan | Melihat dashboard semua matra, laporan, jadwal, servis (tanpa form dan pengaturan) |
| Pimpinan Ketua Tim | Melihat tim para Ketua Tim yang dipilihnya, dashboard matranya sendiri |
| Ketua Tim | Mengelola anggota timnya, melihat laporan dan dashboard timnya, mencatat servis kendaraan timnya |
| Tim Pemeriksaan | Form Pemeriksaan |
| Tim Perbaikan | Form Perbaikan |
| Tim Penambahan Data | Form Tambah |
| Tim Pemeriksaan Rusak/Tidak Layak | Form Rusak/Tidak Layak Pakai |

Akun Pimpinan dan Pimpinan Ketua Tim hanya bisa dibuat, diubah, dan dihapus oleh superuser.
Matra dan satuan anggota tim selalu mengikuti Ketua Tim-nya. Password awal akun baru
adalah `12345` — minta setiap pengguna menggantinya lewat menu Ganti Password.

Servis rutin dicatat dari dashboard: klik kartu Perlu Servis (atau kartu lain) → **Daftar kendaraan** →
**Catat Servis**. Hitungan KM dan bulannya mulai lagi dari servis itu. Catatan yang salah hanya bisa
diubah atau dihapus superuser di Admin Panel, bagian Servis.

Golongan kendaraan: Golongan B, Motor, Kendaraan Diesel, Jeep Diesel, RANPUR, RANTIS, RANSUS,
RANUM. Form pemeriksaan tersedia untuk semuanya kecuali RANPUR dan RANUM.

## Mengembangkan tanpa Podman

```bash
uv sync
./scripts/build-css.sh
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

Menjalankan test:

```bash
uv run python manage.py test accounts fleet
```

Tes perilaku halaman di browser (`accounts/tests_browser.py`) dilewati bila Playwright atau Google
Chrome tidak ada. Untuk menjalankannya: `uv run --with playwright python manage.py test accounts.tests_browser`.

Semua test harus lulus: satu kegagalan saja berarti ada masalah baru. Pengukuran CPU dan RAM di
`accounts/tests_server.py` dilewati di luar Linux.

## Susunan folder

| Folder / berkas | Isi |
|---|---|
| `accounts/` | Pengguna dan peran, form pemeriksaan/perbaikan/rusak, laporan, dashboard, VPN, backup |
| `fleet/` | Kendaraan, jadwal, servis, QR code, API |
| `harwat_main/` | Pengaturan Django, URL, penyimpanan foto |
| `templates/`, `static/` | Tampilan (HTMX, Alpine.js, Tailwind) |
| `podman/` | Berkas compose, nginx, PostgreSQL, Garage, WireGuard |
| `scripts/` | `build-css.sh`, `pasang-komponen.sh`, `siapkan-tls.sh`, `perbarui-tls.sh` |
| `docs/` | Catatan rancangan infrastruktur |
