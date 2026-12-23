# Rehber: yerel makine denetçisi

Görev: `guvenlik yerel` bulgularını yorumlamak. Paket root'suz çalışır; root gerektiren düzeltmeleri kullanıcı
kendisi uygular (komutu göster, çalıştırma).

## Kontrol listesi

- [ ] **Dinleyen portlar** (`ss -tulpn`): `0.0.0.0` / `[::]` üzerinde dinleyen her servis için: gerekli mi?
      Yalnız yerel kullanılıyorsa `127.0.0.1`'e bağla (ör. veritabanı, geliştirme sunucusu, Ollama, Jupyter).
- [ ] Docker yayımladığı portları güvenlik duvarını atlayarak açar: `-p 127.0.0.1:8080:80` biçimi öner.
- [ ] **Güvenlik duvarı**: nftables/firewalld/ufw etkin mi? Gelen varsayılan: reddet; yalnız gerekli portlara izin.
      Örnek (kullanıcı çalıştırır): `sudo systemctl enable --now firewalld` ya da nftables kural dosyası.
      Birimin etkin olması yetmez: "gelen varsayılan açık" bulgusu duvarın kuralsız her bağlantıyı kabul ettiğini söyler.
      "Okunamadı" sonucu duvarın kapalı olduğu anlamına gelmez: kuralları kullanıcı `sudo nft list ruleset` ile kendisi
      gözden geçirir.
      Önce gereken yerel ağ izinlerini (ve uzaktan bağlıysa SSH'yi) ekletip sonra `sudo ufw default deny incoming` öner.
- [ ] **SSH** (açıksa): `PasswordAuthentication no`, `PermitRootLogin no`, yalnız anahtar; gerekirse yalnız LAN.
- [ ] **Güncellemeler**: `pacman -Syu` düzenli; çekirdek güncellemesinden sonra yeniden başlatma.
- [ ] **lynis** uyarıları (`warning`, orta): tek tek oku; `suggestion` (düşük) listesinden yalnız uygulanabilir
      olanları seç. Kontrol kimliği (ör. `AUTH-9286`) bağlantısı bulguda var.
- [ ] **Disk şifreleme** (LUKS) ve ekran kilidi: kullanıcıya sor (dizüstüyse önemli).
- [ ] **Sırlar**: `~/.ssh` 0700, özel anahtarlar 0600; `~/.config` altındaki token dosyaları 0600.
- [ ] **Otomatik başlayan servisler**: `systemctl --user list-unit-files --state=enabled` ve sistem servisleri;
      tanınmayanları sor.

## Yorumlama

- Tarayıcı, KDE Connect, Syncthing, CUPS gibi bilinen masaüstü servisleri `0.0.0.0` dinleyebilir; gerekli mi diye
  sor, gerekliyse `kabul --not "..."`.
- lynis root'suz çalıştığında bazı testleri atlar; bu eksiklik değil, raporda belirt.
- "Bulgu sayılmayan uyarılar" satırı yanlış olduğu doğrulanan ya da yönetici izni olmadan bakılamayan testleri gösterir.
- lynis'in sürüm, DNS ve depo sorguları kapalıdır. Bekleyen güncelleme sayısı son `pacman -Sy` anına göredir.
