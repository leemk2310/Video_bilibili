---
name: bili-vietsub
description: Tải video Bilibili (hoặc video local có hardsub tiếng Trung), che toàn bộ chữ Trung (sub + remark/chú thích) bằng dải blur, dịch sang tiếng Việt và chèn sub Việt lên đúng chỗ. Dùng khi người dùng đưa link bilibili.com / b23.tv, hoặc nhờ vietsub một video hoạt hình/phim Trung.
argument-hint: <link bilibili hoặc đường dẫn video> [ghi chú: tên nhân vật, xưng hô, banner...]
---

# Bilibili → Vietsub (che sub Trung, chèn sub Việt)

Script: `bilisub.py` nằm cùng thư mục với file này:
`$SKILL_DIR = D:\antigravity-testing-kit-main\antigravity-testing-kit-main\.agent\Video_workflows\bili-vietsub`

> **Quy tắc thư mục (bắt buộc):** mọi thứ của workflow video nằm trong
> `D:\antigravity-testing-kit-main\antigravity-testing-kit-main\.agent\Video_workflows\`.
> Không ghi file vào thư mục của dự án khác (vd. `cyrus/`). Mỗi lần chạy (mỗi video/phiên mới)
> tạo một thư mục **mới** trong `Video_workflows\projects\`, không dùng lại thư mục của lần chạy cũ.
Đầu vào: `$ARGUMENTS` (link Bilibili, hoặc đường dẫn tới file video có sẵn).

Kết quả giống clip mẫu: một dải mờ cố định ở đáy che sub Trung, sub Việt trắng viền đen
nằm giữa dải; chữ Trung ở chỗ khác (remark, tên nhân vật, chú thích, watermark chữ)
được blur đúng khung chữ trong lúc nó xuất hiện, kèm bản dịch nếu có.

## Quy trình

### 0. Chuẩn bị (lần đầu)
```
python "$SKILL_DIR/bilisub.py" doctor
```
Thiếu gì thì cài theo gợi ý của lệnh (`python -m pip install -U yt-dlp rapidocr-onnxruntime opencv-python-headless`, ffmpeg qua winget).

Thư mục làm việc: tạo mới `Video_workflows\projects\<YYYY-MM-DD>_<tên ngắn>\` (vd. `2026-12-02_BV1xx_tap11`). Nếu tên đã tồn tại thì thêm hậu tố `_2`, `_3`... thay vì ghi đè. Dưới đây gọi là `$WORK`.

### 1. Lấy video
- Link Bilibili:
  ```
  python "$SKILL_DIR/bilisub.py" download "<link>" --work "$WORK"
  ```
  Bilibili chỉ cho 480p/720p khi chưa đăng nhập. Muốn 1080p: thêm `--cookies-from-browser edge` (hoặc chrome/firefox, với trình duyệt đã đăng nhập Bilibili). Video nhiều tập: dùng link có `?p=N` cho từng tập.
- File có sẵn: copy vào `$WORK/source.mp4`.

### 2. Quét chữ Trung (OCR)
```
python "$SKILL_DIR/bilisub.py" ocr --work "$WORK"
```
Chạy bằng CPU, một tập 20 phút mất khoảng 20–40 phút → chạy nền (`run_in_background`) và báo người dùng. Muốn nhanh hơn thì dùng `--fps 2` (timing kém chính xác hơn). Muốn thử trước thì dùng `--start 0 --end 120`.

Kết quả:
- `events.json`: mọi dòng chữ Trung có thời gian, vị trí và loại `sub` / `remark`, cùng dải blur `band` tự tính.
- `translate.json`: danh sách `{id, kind, t, zh, vi}` để dịch.
- `zh.srt`: sub Trung để tham khảo.

Kiểm tra nhanh: nếu sub bị nhận nhầm thành remark (hoặc ngược lại), chạy lại với `--sub-zone` khác (mặc định 0.70 = nửa dưới 30% khung hình).

### 3. Dịch (Claude làm, không cần API key)
Đọc `$WORK/translate.json` và điền trường `vi` cho **mọi** dòng, giữ nguyên `id`. Quy tắc:
- Dịch theo ngữ cảnh cả tập: đọc toàn bộ trước rồi mới dịch, giữ tên riêng và xưng hô nhất quán (phim cổ trang/tiên hiệp: ta/ngươi, huynh/đệ/muội, sư phụ/đồ nhi, tiền bối/vãn bối, công tử, cô nương...). Tên người/địa danh dùng âm Hán Việt (阿璃 → A Ly). Nếu người dùng đưa danh sách tên thì theo danh sách đó.
- Ngắn gọn như sub: một câu không quá ~42 ký tự/dòng. Dài hơn thì ngắt bằng `\n`, tối đa 2 dòng.
- Bỏ qua lỗi OCR: nếu `zh` là rác (ký tự lẻ, lặp, sai rõ ràng) hoặc là watermark/logo kênh thì để `"vi": ""`. Chữ đó vẫn bị blur nhưng không hiện bản dịch.
- `remark` (tên nhân vật, chú thích, chữ trên biển hiệu...): dịch ngắn. Tên nhân vật xuất hiện kèm chức danh thì giữ format, vd `Hứa Thanh – Thần Nhãn`.
- Dòng sub bị OCR tách thành vài id gần nhau cùng một câu: dịch gộp vào id đầu, các id sau để `""`.
- File dài (>150 dòng): dịch theo từng khối ~100 dòng, ghi file sau mỗi khối (Edit/Write), nhưng giữ bảng tên riêng chung cho cả tập.

Ghi lại file đúng định dạng JSON (mảng, mỗi object một dòng, UTF-8).

Nếu người dùng có sẵn file `.srt` tiếng Việt thì bỏ bước này và dùng `--srt` ở bước 4. Remark vẫn bị blur.

### 4. Render
Xem thử 60 giây đầu trước:
```
python "$SKILL_DIR/bilisub.py" render --work "$WORK" --preview 60
```
Mở `$WORK/preview.mp4` cho người dùng xem. Ổn thì render bản đủ (chạy nền):
```
python "$SKILL_DIR/bilisub.py" render --work "$WORK"
```
→ `$WORK/out.mp4`, kèm `vi.srt` / `vi.ass` để sửa tay trong CapCut nếu cần.

Tuỳ chọn hay dùng:
| Tuỳ chọn | Tác dụng |
|---|---|
| `--banner "Nội dung gây ám ảnh và kinh dị. Không khuyến khích trẻ em xem."` | dải chữ nền vàng ở góc trái trên (như clip mẫu, đồng thời che chữ góc đó) |
| `--logo logo.png` | logo ở góc phải trên |
| `--band 0.80,0.95` | tự đặt dải blur (tỉ lệ chiều cao) nếu dải tự tính lệch |
| `--band-mode sub` | chỉ blur lúc có sub Trung (mặc định `always`: luôn blur như mẫu) |
| `--blur 30 --dim 0.1` | mờ hơn / tối hơn |
| `--font "Roboto" --font-scale 0.058` | đổi font / cỡ chữ sub Việt |
| `--srt vi.srt` | dùng sub Việt có sẵn |
| `--no-remarks` | không xử lý remark |

### 5. Báo lại cho người dùng
Đường dẫn `out.mp4`, số câu sub/remark, những chỗ OCR đáng ngờ đã bỏ qua, và bảng tên riêng đã dùng để lần sau giữ nhất quán. Bảng tên có thể lưu vào `Video_workflows\names\<tên phim>.md` (dùng chung cho mọi tập của một bộ phim) để các tập sau đọc lại trước khi dịch.

## Lỗi thường gặp
- `HTTP Error 412` / chỉ có 360p khi tải: cần cookies (`--cookies-from-browser`).
- Sub Việt bị lệch so với dải blur: render lại với `--band`.
- Remark không được che: OCR bỏ sót vì chữ nghệ thuật/mờ → chạy lại `ocr` với `--min-score 0.4` hoặc `--fps 6`. Bản dịch cũ trong translate.json được giữ theo `id`, nhưng id có thể đổi khi kết quả OCR đổi. Hãy kiểm tra lại.
- Chữ ký tự lạ ở sub Việt: font không có dấu tiếng Việt → dùng `--font Arial`.
