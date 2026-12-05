# Önerilen iş akışı (elle uygulanmalı)

`daily-check.yml` bu klasörde duruyor çünkü GitHub, `workflow` yetkisi olmayan bir token'ın
`.github/workflows` altındaki dosyaları değiştirmesine izin vermiyor.

Uygulamak için: bu dosyanın içeriğini GitHub'da `.github/workflows/daily-check.yml` üzerine
yapıştırın (Edit → yapıştır → Commit) ya da yerelde kopyalayıp push edin. Sonra bu klasörü silebilirsiniz.

Yeni dosya şunları ekler: dry_run girdisi, action'ların commit SHA'sına sabitlenmesi,
hash doğrulamalı kurulum (`requirements.lock`), testlerin çalıştırılması, pipeline çalışırken
token'ın .git/config'te bırakılmaması ve `seen.json` push'unda `pull --rebase` + yeniden deneme
(+ `always()` ile kısmi ilerlemenin kaydı).

Eski iş akışı yeni kodla da çalışır; bu dosya uygulanmadan hiçbir şey bozulmaz,
yalnızca yukarıdaki iyileştirmeler ve dry_run seçeneği devreye girmez.
