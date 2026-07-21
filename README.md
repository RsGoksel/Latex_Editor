# TexForge — kendi self-hosted LaTeX editörümüz

Overleaf'in ücretli/Docker'lı yollarına gerek kalmadan, makalelerimizi derleyen **tectonic**
üstüne kurulmuş hafif bir web editör. http://localhost:7000

## Neden kendi editörümüz
- Makaleler zaten tectonic ile derleniyor → editörde gördüğün PDF, makalenin gerçek PDF'i.
- Docker/root gerekmez; bağımlılık yalnız Flask (venv içinde) + yerel CodeMirror.
- Kod bizim: sonraki adımlarda RAG/Claude entegrasyonu, sürüm-geçmişi, çoklu-kullanıcı eklenebilir.

## Kullanım
    ~/TexForge/.venv/bin/python app.py     # port 7000
Üstteki seçiciden proje seç → soldan dosya aç → düzenle → **Derle (⌘/Ctrl+Enter)** → sağda PDF.
Kaydet: ⌘/Ctrl+S. "Log" düğmesi tectonic çıktısını açar.

## Projeler
`projects.json` mevcut dizinleri kayda alır (kopyalama yok, yerinde düzenleme):
- makale-1-leaderboard → docs/paper_ood_generalization/latex
- makale-2-k47xl → docs/paper_k47xl/latex
- makale-1b-robust → docs/paper_robust_asr/latex
"+ proje" düğmesi: ad + dizin yolu ver (boş yol = projects/ altında yeni boş proje).

## Güvenlik
Her istekteki yol proje köküne göre resolve edilip kök-dışına çıkarsa reddedilir
(`../../etc/passwd` ve `../../tmp/...` yazma denemeleri test edildi → bloklandı).
Sunucu 0.0.0.0:7000'de dinler; dışa açacaksan önüne kimlik doğrulama koy.

## Doğrulanmış (2026-07-21)
- makale-1 derlemesi: rc=0, 3.5 sn, 661KB PDF üretildi ve arayüzde görüntülendi.
- Yol-kaçış testleri: okuma ve yazma denemeleri reddedildi.
